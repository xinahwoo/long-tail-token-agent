import io
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from agent import analyze as analyze_mod
from agent import coingecko
from app import Handler


def _fake_http_response(payload: dict):
    body = json.dumps(payload).encode()
    resp = mock.MagicMock()
    resp.read.return_value = body
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


def _http_error(url: str, code: int, msg: str = "error") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, msg, {}, io.BytesIO(b"{}"))


def _headers_lower(req: urllib.request.Request) -> dict[str, str]:
    return {k.lower(): v for k, v in req.header_items()}


class TestPlanSelection(unittest.TestCase):
    def test_no_keys_and_whitespace_keys_degraded(self):
        for env in (
            {},
            {"COINGECKO_PRO_API_KEY": "   ", "COINGECKO_DEMO_API_KEY": "\t", "COINGECKO_API_KEY": " \n "},
        ):
            cfg = coingecko.resolve_coingecko_config(env)
            self.assertEqual(cfg.plan, "degraded")
            self.assertEqual(cfg.base_url, coingecko.GT_BASE)
            self.assertIsNone(cfg.header_name)
            self.assertFalse(cfg.is_configured)
            self.assertEqual(cfg.auth_headers(), {})

    def test_explicit_pro_key(self):
        cfg = coingecko.resolve_coingecko_config({"COINGECKO_PRO_API_KEY": "  cg-pro-placeholder  "})
        self.assertEqual(cfg.plan, "pro")
        self.assertEqual(cfg.base_url, "https://pro-api.coingecko.com/api/v3")
        self.assertEqual(cfg.header_name, "x-cg-pro-api-key")
        self.assertEqual(cfg.env_var, "COINGECKO_PRO_API_KEY")
        self.assertTrue(cfg.is_configured)
        self.assertEqual(cfg.auth_headers(), {"x-cg-pro-api-key": "cg-pro-placeholder"})

    def test_explicit_demo_key(self):
        cfg = coingecko.resolve_coingecko_config({"COINGECKO_DEMO_API_KEY": "cg-demo-placeholder"})
        self.assertEqual(cfg.plan, "demo")
        self.assertEqual(cfg.base_url, "https://api.coingecko.com/api/v3")
        self.assertEqual(cfg.header_name, "x-cg-demo-api-key")
        self.assertEqual(cfg.env_var, "COINGECKO_DEMO_API_KEY")
        self.assertTrue(cfg.is_configured)
        self.assertEqual(cfg.auth_headers(), {"x-cg-demo-api-key": "cg-demo-placeholder"})

    def test_precedence_pro_over_demo_over_legacy(self):
        cfg = coingecko.resolve_coingecko_config({
            "COINGECKO_PRO_API_KEY": "pro-secret-placeholder",
            "COINGECKO_DEMO_API_KEY": "demo-secret-placeholder",
            "COINGECKO_API_KEY": "legacy-secret-placeholder",
        })
        self.assertEqual(cfg.plan, "pro")
        self.assertEqual(cfg.env_var, "COINGECKO_PRO_API_KEY")

        cfg2 = coingecko.resolve_coingecko_config({
            "COINGECKO_DEMO_API_KEY": "demo-secret-placeholder",
            "COINGECKO_API_KEY": "legacy-secret-placeholder",
            "COINGECKO_API_PLAN": "pro",
        })
        self.assertEqual(cfg2.plan, "demo")
        self.assertEqual(cfg2.env_var, "COINGECKO_DEMO_API_KEY")

    def test_legacy_coingecko_api_key_plans(self):
        cfg_default = coingecko.resolve_coingecko_config({"COINGECKO_API_KEY": "legacy-key"})
        self.assertEqual(cfg_default.plan, "demo")
        self.assertEqual(cfg_default.base_url, coingecko.CG_DEMO_BASE)
        self.assertEqual(cfg_default.header_name, "x-cg-demo-api-key")
        self.assertEqual(cfg_default.env_var, "COINGECKO_API_KEY")

        for plan_val in ("pro", "PRO", "Analyst", " analyst "):
            cfg_pro = coingecko.resolve_coingecko_config({
                "COINGECKO_API_KEY": "legacy-key",
                "COINGECKO_API_PLAN": plan_val,
            })
            self.assertEqual(cfg_pro.plan, "pro")
            self.assertEqual(cfg_pro.base_url, coingecko.CG_PRO_BASE)
            self.assertEqual(cfg_pro.header_name, "x-cg-pro-api-key")

        cfg_demo = coingecko.resolve_coingecko_config({
            "COINGECKO_API_KEY": "legacy-key",
            "COINGECKO_API_PLAN": "DEMO",
        })
        self.assertEqual(cfg_demo.plan, "demo")
        self.assertEqual(cfg_demo.base_url, coingecko.CG_DEMO_BASE)

    def test_legacy_invalid_plan_raises(self):
        with self.assertRaises(ValueError):
            coingecko.resolve_coingecko_config({
                "COINGECKO_API_KEY": "legacy-key",
                "COINGECKO_API_PLAN": "enterprise",
            })

    def test_explicit_pro_ignores_coingecko_api_plan(self):
        cfg = coingecko.resolve_coingecko_config({
            "COINGECKO_PRO_API_KEY": "pro-only",
            "COINGECKO_API_PLAN": "demo",
        })
        self.assertEqual(cfg.plan, "pro")
        self.assertEqual(cfg.base_url, coingecko.CG_PRO_BASE)

    def test_secret_never_in_repr_or_status(self):
        secret = "DO-NOT-LEAK-KEY-12345"
        env = {"COINGECKO_PRO_API_KEY": secret}
        cfg = coingecko.resolve_coingecko_config(env)
        status = coingecko.get_status(env)
        self.assertNotIn(secret, repr(cfg))
        self.assertNotIn(secret, json.dumps(status))
        self.assertEqual(status, {
            "coingecko_key_configured": True,
            "coingecko_plan": "pro",
            "mode": "coingecko-pro",
        })


class TestHostAndHeaderSelection(unittest.TestCase):
    MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"

    def test_pro_requests_host_and_header(self):
        captured: list[urllib.request.Request] = []
        secret = "pro-placeholder-secret"

        def fake_urlopen(req, timeout=15.0):
            captured.append(req)
            if "/coins/solana/contract/" in req.full_url:
                return _fake_http_response({
                    "name": "USD Coin",
                    "symbol": "usdc",
                    "market_data": {
                        "current_price": {"usd": 1.0},
                        "market_cap": {"usd": 30_000_000_000},
                        "fully_diluted_valuation": {"usd": 30_000_000_000},
                        "total_volume": {"usd": 5_000_000_000},
                        "price_change_percentage_24h": 0.01,
                    },
                })
            if req.full_url.endswith("/pools"):
                return _fake_http_response({
                    "data": [{
                        "type": "pool",
                        "attributes": {
                            "name": "SOL / USDC",
                            "reserve_in_usd": "12000000",
                            "volume_usd": {"h24": "45000000"},
                            "price_change_percentage": {"h24": "0.02"},
                        },
                        "relationships": {"dex": {"data": {"id": "orca"}}},
                    }]
                })
            return _fake_http_response({
                "data": {"attributes": {"name": "USD Coin", "symbol": "USDC", "total_reserve_in_usd": "25000000"}},
                "included": [],
            })

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = coingecko.fetch_market(self.MINT, env={"COINGECKO_PRO_API_KEY": secret})

        self.assertEqual(len(captured), 3)
        for req in captured:
            self.assertTrue(req.full_url.startswith("https://pro-api.coingecko.com/api/v3/"))
            hdrs = _headers_lower(req)
            self.assertEqual(hdrs.get("x-cg-pro-api-key"), secret)
            self.assertNotIn("x-cg-demo-api-key", hdrs)
        self.assertEqual(res["plan"], "pro")
        self.assertFalse(res["degraded"])
        self.assertNotIn(secret, json.dumps(res))

    def test_demo_requests_host_and_header(self):
        captured: list[urllib.request.Request] = []
        secret = "demo-placeholder-secret"

        def fake_urlopen(req, timeout=15.0):
            captured.append(req)
            if "/coins/solana/contract/" in req.full_url:
                return _fake_http_response({
                    "name": "USD Coin",
                    "symbol": "usdc",
                    "market_data": {"current_price": {"usd": 1.0}},
                })
            return _fake_http_response({
                "data": {"attributes": {"total_reserve_in_usd": "1000000"}},
                "included": [{
                    "type": "pool",
                    "attributes": {
                        "name": "SOL / USDC",
                        "reserve_in_usd": "1000000",
                        "volume_usd": {"h24": "500000"},
                        "price_change_percentage": {"h24": "0.1"},
                    },
                    "relationships": {"dex": {"data": {"id": "raydium"}}},
                }],
            })

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = coingecko.fetch_market(self.MINT, env={"COINGECKO_DEMO_API_KEY": secret})

        self.assertEqual(len(captured), 2)
        for req in captured:
            self.assertTrue(req.full_url.startswith("https://api.coingecko.com/api/v3/"))
            hdrs = _headers_lower(req)
            self.assertEqual(hdrs.get("x-cg-demo-api-key"), secret)
            self.assertNotIn("x-cg-pro-api-key", hdrs)
        self.assertEqual(res["plan"], "demo")
        self.assertFalse(res["degraded"])
        self.assertNotIn(secret, json.dumps(res))

    def test_no_key_degraded_uses_geckoterminal_without_cg_headers(self):
        captured: list[urllib.request.Request] = []

        def fake_urlopen(req, timeout=15.0):
            captured.append(req)
            if req.full_url.endswith("/pools"):
                return _fake_http_response({"data": []})
            return _fake_http_response({
                "data": {"attributes": {"name": "Token", "symbol": "TKN", "price_usd": "0.5"}}
            })

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = coingecko.fetch_market(self.MINT, env={})

        self.assertEqual(len(captured), 2)
        for req in captured:
            self.assertTrue(req.full_url.startswith("https://api.geckoterminal.com/api/v2/"))
            hdrs = _headers_lower(req)
            self.assertNotIn("x-cg-pro-api-key", hdrs)
            self.assertNotIn("x-cg-demo-api-key", hdrs)
        self.assertTrue(res["degraded"])
        self.assertEqual(res["plan"], "degraded")
        self.assertIn("DEGRADED MODE", res["source"])

    def test_legacy_key_with_analyst_plan_uses_pro_host_and_header(self):
        captured: list[urllib.request.Request] = []
        secret = "legacy-analyst-secret"

        def fake_urlopen(req, timeout=15.0):
            captured.append(req)
            if "/coins/solana/contract/" in req.full_url:
                return _fake_http_response({"name": "Tok", "symbol": "tok", "market_data": {}})
            if req.full_url.endswith("/pools"):
                return _fake_http_response({"data": []})
            return _fake_http_response({"data": {"attributes": {"total_reserve_in_usd": "1000"}}})

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = coingecko.fetch_market(
                self.MINT,
                env={"COINGECKO_API_KEY": secret, "COINGECKO_API_PLAN": "analyst"},
            )

        self.assertTrue(captured)
        for req in captured:
            self.assertTrue(req.full_url.startswith("https://pro-api.coingecko.com/api/v3/"))
            self.assertEqual(_headers_lower(req).get("x-cg-pro-api-key"), secret)
        self.assertEqual(res["plan"], "pro")
        self.assertNotIn(secret, json.dumps(res))

    def test_demo_fetches_pools_endpoint_when_included_empty(self):
        urls: list[str] = []

        def fake_urlopen(req, timeout=15.0):
            urls.append(req.full_url)
            if "/coins/solana/contract/" in req.full_url:
                return _fake_http_response({"name": "Tok", "symbol": "tok", "market_data": {}})
            if req.full_url.endswith("/pools"):
                return _fake_http_response({
                    "data": [{
                        "type": "pool",
                        "attributes": {"name": "TOK / SOL", "reserve_in_usd": "25000"},
                        "relationships": {"dex": {"data": None}},
                    }]
                })
            return _fake_http_response({"data": {"attributes": {"name": "Tok"}}, "included": []})

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = coingecko.fetch_market(self.MINT, env={"COINGECKO_DEMO_API_KEY": "demo-key"})

        self.assertEqual(len(urls), 3)
        self.assertTrue(urls[-1].endswith("/pools"))
        self.assertEqual(res["pools"][0]["dex"], None)
        self.assertEqual(res["liquidity_usd"], 25_000.0)


class TestResponseParsing(unittest.TestCase):
    MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"

    def test_pro_full_response_and_pools(self):
        def fake_urlopen(req, timeout=15.0):
            if "/coins/solana/contract/" in req.full_url:
                return _fake_http_response({
                    "name": "Bonk",
                    "symbol": "bonk",
                    "market_data": {
                        "current_price": {"usd": 0.000025},
                        "market_cap": {"usd": 1_800_000_000},
                        "fully_diluted_valuation": {"usd": 2_200_000_000},
                        "total_volume": {"usd": 350_000_000},
                        "price_change_percentage_24h": 4.2,
                    },
                })
            if req.full_url.endswith("/pools"):
                return _fake_http_response({
                    "data": [{
                        "type": "pool",
                        "attributes": {
                            "name": "BONK / SOL",
                            "reserve_in_usd": "14500000.5",
                            "volume_usd": {"h24": "90000000"},
                            "price_change_percentage": {"h24": "4.5"},
                        },
                        "relationships": {"dex": {"data": {"id": "raydium"}}},
                    }]
                })
            return _fake_http_response({
                "data": {"attributes": {"total_reserve_in_usd": "32000000"}},
                "included": [{"type": "token", "attributes": {"name": "ignored"}}],
            })

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = coingecko.fetch_market(self.MINT, env={"COINGECKO_PRO_API_KEY": "pro-key"})

        self.assertEqual(res["name"], "Bonk")
        self.assertEqual(res["symbol"], "BONK")
        self.assertAlmostEqual(res["price_usd"], 0.000025)
        self.assertEqual(res["market_cap_usd"], 1_800_000_000.0)
        self.assertEqual(res["fdv_usd"], 2_200_000_000.0)
        self.assertEqual(res["volume_24h_usd"], 350_000_000.0)
        self.assertEqual(res["price_change_24h_pct"], 4.2)
        self.assertEqual(res["liquidity_usd"], 32_000_000.0)
        self.assertEqual(len(res["pools"]), 1)
        self.assertEqual(res["pools"][0]["dex"], "raydium")
        self.assertTrue(res["core_listed"])
        self.assertFalse(res["degraded"])
        self.assertIn("fetched_at", res)
        self.assertIn("/coins/solana/contract", res["source"])
        self.assertIn("/onchain/networks/solana/tokens/pools", res["source"])

    def test_long_tail_404_on_coins_falls_back_to_onchain(self):
        def fake_urlopen(req, timeout=15.0):
            if "/coins/solana/contract/" in req.full_url:
                raise _http_error(req.full_url, 404, "Not Found")
            if req.full_url.endswith("/pools"):
                return _fake_http_response({
                    "data": [
                        {
                            "type": "pool",
                            "attributes": {
                                "name": "TAIL / SOL",
                                "reserve_in_usd": "20000",
                                "volume_usd": {"h24": "5000"},
                                "price_change_percentage": {"h24": "-12.5"},
                            },
                            "relationships": {"dex": {"data": {"id": "meteora"}}},
                        },
                        {
                            "type": "pool",
                            "attributes": {
                                "name": "TAIL / USDC",
                                "reserve_in_usd": "10000",
                                "volume_usd": {"h24": "1500"},
                            },
                            "relationships": {"dex": {"data": {"id": "orca"}}},
                        },
                    ]
                })
            return _fake_http_response({
                "data": {
                    "attributes": {
                        "name": "Long Tail",
                        "symbol": "TAIL",
                        "price_usd": "0.0042",
                        "market_cap_usd": None,
                        "fdv_usd": "420000",
                        "volume_usd": {"h24": "6500"},
                        "total_reserve_in_usd": None,
                    }
                },
                "included": [{"type": "dex", "attributes": {"name": "not-a-pool"}}],
            })

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = coingecko.fetch_market(self.MINT, env={"COINGECKO_PRO_API_KEY": "pro-key"})

        self.assertFalse(res["core_listed"])
        self.assertEqual(res["name"], "Long Tail")
        self.assertEqual(res["symbol"], "TAIL")
        self.assertAlmostEqual(res["price_usd"], 0.0042)
        self.assertIsNone(res["market_cap_usd"])
        self.assertEqual(res["fdv_usd"], 420_000.0)
        self.assertEqual(res["volume_24h_usd"], 6500.0)
        self.assertEqual(res["price_change_24h_pct"], -12.5)
        self.assertEqual(res["liquidity_usd"], 30_000.0)  # summed pools fallback
        self.assertTrue(any("/coins" in l for l in res["limitations"]))
        self.assertTrue(any("sum of reserves" in l for l in res["limitations"]))

    def test_pools_endpoint_failure_falls_back_to_included_pools(self):
        def fake_urlopen(req, timeout=15.0):
            if "/coins/solana/contract/" in req.full_url:
                return _fake_http_response({"name": "Tok", "symbol": "tok", "market_data": {}})
            if req.full_url.endswith("/pools"):
                raise _http_error(req.full_url, 500, "Server Error")
            return _fake_http_response({
                "data": {"attributes": {"total_reserve_in_usd": "50000"}},
                "included": [
                    {"type": "token", "attributes": {"name": "ignore-me"}},
                    {
                        "type": "pool",
                        "attributes": {"name": "TOK / SOL", "reserve_in_usd": "50000"},
                        "relationships": {"dex": {"data": {"id": "raydium"}}},
                    },
                ],
            })

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = coingecko.fetch_market(self.MINT, env={"COINGECKO_PRO_API_KEY": "pro-key"})

        self.assertEqual(len(res["pools"]), 1)
        self.assertEqual(res["pools"][0]["name"], "TOK / SOL")
        self.assertEqual(res["liquidity_usd"], 50_000.0)

    def test_onchain_failure_leaves_liquidity_none(self):
        def fake_urlopen(req, timeout=15.0):
            if "/coins/solana/contract/" in req.full_url:
                return _fake_http_response({
                    "name": "Tok",
                    "symbol": "tok",
                    "market_data": {"current_price": {"usd": 2.0}},
                })
            raise _http_error(req.full_url, 503, "Unavailable")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = coingecko.fetch_market(self.MINT, env={"COINGECKO_PRO_API_KEY": "pro-key"})

        self.assertIsNone(res["liquidity_usd"])
        self.assertEqual(res["pools"], [])
        self.assertTrue(res["core_listed"])
        self.assertTrue(any("onchain DEX data unavailable" in l for l in res["limitations"]))

    def test_both_404_raises_lookup_error(self):
        def fake_urlopen(req, timeout=15.0):
            raise _http_error(req.full_url, 404, "Not Found")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with self.assertRaises(LookupError):
                coingecko.fetch_market(self.MINT, env={"COINGECKO_PRO_API_KEY": "pro-key"})

    def test_coins_404_and_onchain_503_raises_runtime_error(self):
        def fake_urlopen(req, timeout=15.0):
            if "/coins/solana/contract/" in req.full_url:
                raise _http_error(req.full_url, 404, "Not Found")
            raise _http_error(req.full_url, 503, "Service Unavailable")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with self.assertRaises(RuntimeError) as ctx:
                coingecko.fetch_market(self.MINT, env={"COINGECKO_PRO_API_KEY": "pro-key"})
        self.assertIn("HTTP 503", str(ctx.exception))

    def test_auth_error_raises_without_leaking_key(self):
        secret = "SUPER-SECRET-SHOULD-NOT-APPEAR"

        for code in (401, 403):
            def fake_urlopen(req, timeout=15.0, err_code=code):
                raise _http_error(req.full_url, err_code, "Auth Error")

            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                with self.assertRaises(RuntimeError) as ctx:
                    coingecko.fetch_market(self.MINT, env={"COINGECKO_PRO_API_KEY": secret})
            self.assertIn(f"HTTP {code}", str(ctx.exception))
            self.assertIn("COINGECKO_PRO_API_KEY", str(ctx.exception))
            self.assertNotIn(secret, str(ctx.exception))

        # /coins 200 + /onchain 403 degrades gracefully with limitation
        def fake_partial_403(req, timeout=15.0):
            if "/coins/solana/contract/" in req.full_url:
                return _fake_http_response({"name": "Tok", "symbol": "tok", "market_data": {}})
            raise _http_error(req.full_url, 403, "Forbidden")

        with mock.patch("urllib.request.urlopen", side_effect=fake_partial_403):
            res = coingecko.fetch_market(self.MINT, env={"COINGECKO_PRO_API_KEY": secret})
        self.assertTrue(res["core_listed"])
        self.assertTrue(any("HTTP 403" in l for l in res["limitations"]))

    def test_parse_pools_handles_null_dex_data_and_non_dicts(self):
        items = [
            "not-a-dict",
            {"type": "token", "attributes": {"name": "skip"}},
            {
                "type": "pool",
                "attributes": {"name": "POOL-1", "reserve_in_usd": "100"},
                "relationships": {"dex": {"data": None}},
            },
        ]
        pools = coingecko._parse_pools(items)
        self.assertEqual(len(pools), 1)
        self.assertIsNone(pools[0]["dex"])
        self.assertEqual(pools[0]["reserve_in_usd"], 100.0)

    def test_geckoterminal_parsing_and_404(self):
        def fake_ok(req, timeout=15.0):
            if req.full_url.endswith("/pools"):
                return _fake_http_response({
                    "data": [{
                        "type": "pool",
                        "attributes": {
                            "name": "GT / SOL",
                            "reserve_in_usd": "12345",
                            "volume_usd": {"h24": "678"},
                            "price_change_percentage": {"h24": "3.3"},
                        },
                        "relationships": {"dex": {"data": {"id": "orca"}}},
                    }]
                })
            return _fake_http_response({
                "data": {
                    "attributes": {
                        "name": "GT Token",
                        "symbol": "GTT",
                        "price_usd": "0.1",
                        "market_cap_usd": "100000",
                        "fdv_usd": "200000",
                        "volume_usd": {"h24": "900"},
                        "total_reserve_in_usd": None,
                    }
                }
            })

        with mock.patch("urllib.request.urlopen", side_effect=fake_ok):
            res = coingecko.fetch_market(self.MINT, env={})
        self.assertTrue(res["degraded"])
        self.assertEqual(res["liquidity_usd"], 12345.0)
        self.assertEqual(res["price_change_24h_pct"], 3.3)

        def fake_404(req, timeout=15.0):
            raise _http_error(req.full_url, 404, "Not Found")

        with mock.patch("urllib.request.urlopen", side_effect=fake_404):
            with self.assertRaises(LookupError):
                coingecko.fetch_market(self.MINT, env={})

        def fake_pools_fail(req, timeout=15.0):
            if req.full_url.endswith("/pools"):
                raise _http_error(req.full_url, 503, "Unavailable")
            return _fake_http_response({
                "data": {"attributes": {"name": "GT Token", "symbol": "GTT", "price_usd": "0.1"}}
            })

        with mock.patch("urllib.request.urlopen", side_effect=fake_pools_fail):
            res_no_liq = coingecko.fetch_market(self.MINT, env={})
        self.assertIsNone(res_no_liq["liquidity_usd"])
        self.assertFalse(any("sum of reserves" in l for l in res_no_liq["limitations"]))


class TestAnalyzeAndHealth(unittest.TestCase):
    MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"

    def _mock_onchain(self):
        return {
            "mint": self.MINT,
            "mint_authority": None,
            "freeze_authority": None,
            "decimals": 6,
            "supply_ui": 1_000_000.0,
            "largest_accounts": [{"address": "A", "ui_amount": 100_000.0}],
            "concentration_error": None,
            "source": "Solana JSON-RPC (mock)",
            "fetched_at": "2026-12-11T00:00:00+00:00",
            "slot": 123,
        }

    def test_analyze_preserves_disclaimer_timestamps_and_unverifiable(self):
        unlisted_market = {
            "name": "Tail",
            "symbol": "TAIL",
            "price_usd": 0.01,
            "market_cap_usd": None,
            "fdv_usd": 100_000.0,
            "volume_24h_usd": 10_000.0,
            "price_change_24h_pct": 1.0,
            "liquidity_usd": 500_000.0,
            "pools": [],
            "plan": "pro",
            "core_listed": False,
            "source": "CoinGecko Pro/Analyst API",
            "fetched_at": "2026-12-11T00:00:00+00:00",
            "degraded": False,
            "limitations": [],
        }
        with (
            mock.patch.object(analyze_mod.solana, "fetch_mint_info", return_value=self._mock_onchain()),
            mock.patch.object(analyze_mod.coingecko, "fetch_market", return_value=unlisted_market),
        ):
            report = analyze_mod.analyze(self.MINT)

        self.assertIn("not financial advice", report["disclaimer"].lower())
        self.assertIn("generated_at", report)
        self.assertIn("fetched_at", report["market"])
        self.assertTrue(
            any("core /coins listing" in item for item in report["risk"]["unverifiable"])
        )

        degraded_market = {**unlisted_market, "degraded": True, "plan": "degraded"}
        with (
            mock.patch.object(analyze_mod.solana, "fetch_mint_info", return_value=self._mock_onchain()),
            mock.patch.object(analyze_mod.coingecko, "fetch_market", return_value=degraded_market),
        ):
            report_deg = analyze_mod.analyze(self.MINT)
        self.assertTrue(
            any("GeckoTerminal fallback" in item for item in report_deg["risk"]["unverifiable"])
        )

    def test_analyze_lists_individual_null_market_fields_in_unverifiable(self):
        partial_market = {
            "name": "Partial",
            "symbol": "PART",
            "price_usd": 0.5,
            "market_cap_usd": None,
            "fdv_usd": 500_000.0,
            "volume_24h_usd": None,
            "price_change_24h_pct": None,
            "liquidity_usd": None,
            "pools": [],
            "plan": "pro",
            "core_listed": True,
            "source": "CoinGecko Pro/Analyst API",
            "fetched_at": "2026-12-11T00:00:00+00:00",
            "degraded": False,
            "limitations": [],
        }
        with (
            mock.patch.object(analyze_mod.solana, "fetch_mint_info", return_value=self._mock_onchain()),
            mock.patch.object(analyze_mod.coingecko, "fetch_market", return_value=partial_market),
        ):
            report = analyze_mod.analyze(self.MINT)

        unverifiable = report["risk"]["unverifiable"]
        self.assertTrue(any("market_cap_usd" in item for item in unverifiable))
        self.assertTrue(any("volume_24h_usd" in item for item in unverifiable))
        self.assertTrue(any("price_change_24h_pct" in item for item in unverifiable))
        self.assertTrue(any("DEX pool liquidity" in item for item in unverifiable))
        self.assertFalse(any("price_usd" in item for item in unverifiable))
        self.assertFalse(any("fdv_usd" in item for item in unverifiable))

    def test_analyze_both_sources_fail_yields_unknown_grade(self):
        with (
            mock.patch.object(analyze_mod.solana, "fetch_mint_info", side_effect=RuntimeError("rpc down")),
            mock.patch.object(analyze_mod.coingecko, "fetch_market", side_effect=RuntimeError("cg down")),
        ):
            report = analyze_mod.analyze(self.MINT)
        self.assertEqual(report["risk"]["grade"], "Unknown")
        self.assertEqual(len(report["errors"]), 2)

    def test_health_and_analyze_endpoints_and_no_secret_leak(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def get_health():
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as resp:
                        return resp.status, resp.read().decode()
                except urllib.error.HTTPError as exc:
                    return exc.code, exc.read().decode()

            with mock.patch.dict(os.environ, {}, clear=True):
                code, raw = get_health()
                self.assertEqual(code, 200)
                data = json.loads(raw)
                self.assertEqual(data, {
                    "ok": True,
                    "coingecko_key_configured": False,
                    "coingecko_plan": "degraded",
                    "mode": "degraded-geckoterminal",
                })

            secret = "HEALTH-TEST-SECRET-XYZ"
            with mock.patch.dict(os.environ, {"COINGECKO_PRO_API_KEY": secret}, clear=True):
                code, raw = get_health()
                self.assertEqual(code, 200)
                self.assertNotIn(secret, raw)
                self.assertEqual(json.loads(raw), {
                    "ok": True,
                    "coingecko_key_configured": True,
                    "coingecko_plan": "pro",
                    "mode": "coingecko-pro",
                })

            with mock.patch.dict(os.environ, {"COINGECKO_DEMO_API_KEY": secret}, clear=True):
                code, raw = get_health()
                self.assertEqual(code, 200)
                self.assertNotIn(secret, raw)
                self.assertEqual(json.loads(raw)["mode"], "coingecko-demo")

            with mock.patch.dict(
                os.environ,
                {"COINGECKO_API_KEY": secret, "COINGECKO_API_PLAN": "invalid-plan"},
                clear=True,
            ):
                code, raw = get_health()
                self.assertEqual(code, 500)
                self.assertNotIn(secret, raw)
                self.assertFalse(json.loads(raw)["ok"])

                try:
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/analyze?mint={self.MINT}", timeout=5
                    )
                    self.fail("Expected HTTP 500 for invalid COINGECKO_API_PLAN")
                except urllib.error.HTTPError as exc:
                    self.assertEqual(exc.code, 500)
                    body = exc.read().decode()
                    self.assertNotIn(secret, body)

            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/analyze?sample=1", timeout=5
            ) as resp:
                self.assertEqual(resp.status, 200)
                self.assertTrue(json.loads(resp.read().decode())["sample"])

            try:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/analyze?mint=not-valid", timeout=5
                )
                self.fail("Expected HTTP 400 for invalid mint")
            except urllib.error.HTTPError as exc:
                self.assertEqual(exc.code, 400)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
