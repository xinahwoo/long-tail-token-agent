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
from agent import solana
from app import Handler


def _rpc_response(result: dict):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()
    resp = mock.MagicMock()
    resp.read.return_value = body
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


class TestRedactRpcUrl(unittest.TestCase):
    def test_redacts_query_path_and_credentials(self):
        self.assertEqual(
            solana.redact_rpc_url("https://api.mainnet.solana.com"),
            "https://api.mainnet.solana.com",
        )
        self.assertEqual(
            solana.redact_rpc_url("https://api.mainnet.solana.com/"),
            "https://api.mainnet.solana.com",
        )
        self.assertEqual(
            solana.redact_rpc_url("https://mainnet.helius-rpc.com/?api-key=SECRET-QUERY"),
            "https://mainnet.helius-rpc.com",
        )
        self.assertEqual(
            solana.redact_rpc_url("https://example.quiknode.pro/SECRET-PATH-KEY/"),
            "https://example.quiknode.pro/...",
        )
        self.assertEqual(
            solana.redact_rpc_url(
                "https://user:SECRET-PASS@rpc.example.com:8899/v2/SECRET-PATH?token=SECRET-QUERY"
            ),
            "https://rpc.example.com:8899/...",
        )
        self.assertEqual(
            solana.redact_rpc_url("http://user:pw@[::1]:8899/secret?k=v"),
            "http://[::1]:8899/...",
        )
        self.assertEqual(solana.redact_rpc_url(""), "")
        self.assertEqual(solana.redact_rpc_url("not-a-valid-url/secret"), "<redacted-rpc-url>")


class TestFetchMintInfo(unittest.TestCase):
    MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
    SECRET_PATH = "secret-path-token-999"
    SECRET_QUERY = "secret-query-key-888"
    SECRET_PASS = "secret-basic-pass-777"
    FAKE_RPC = (
        f"https://user:{SECRET_PASS}@rpc.fake.invalid:8899/"
        f"v1/{SECRET_PATH}?api-key={SECRET_QUERY}"
    )

    def _assert_no_secrets(self, text: str) -> None:
        self.assertNotIn(self.SECRET_PATH, text)
        self.assertNotIn(self.SECRET_QUERY, text)
        self.assertNotIn(self.SECRET_PASS, text)
        self.assertNotIn("api-key=", text)
        self.assertNotIn("user:", text)

    def test_fetch_mint_info_parses_fields_and_redacts_source(self):
        def fake_urlopen(req, timeout=15.0):
            payload = json.loads(req.data.decode())
            method = payload["method"]
            if method == "getAccountInfo":
                return _rpc_response({
                    "context": {"slot": 310000123},
                    "value": {
                        "data": {
                            "program": "spl-token",
                            "parsed": {
                                "type": "mint",
                                "info": {
                                    "mintAuthority": "MintAuth111111111111111111111111111111111",
                                    "freezeAuthority": None,
                                    "decimals": 6,
                                    "extensions": [{"extension": "metadataPointer"}],
                                },
                            },
                        }
                    },
                })
            if method == "getTokenSupply":
                return _rpc_response({
                    "value": {"amount": "1000000000", "uiAmountString": "1000.0"}
                })
            if method == "getTokenLargestAccounts":
                return _rpc_response({
                    "value": [
                        {"address": "Holder1", "uiAmountString": "400.0"},
                        {"address": "Holder2", "uiAmount": 150.0},
                    ]
                })
            raise AssertionError(f"Unexpected RPC method {method}")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            info = solana.fetch_mint_info(self.MINT, rpc_url=self.FAKE_RPC)

        self.assertEqual(info["mint"], self.MINT)
        self.assertEqual(info["mint_authority"], "MintAuth111111111111111111111111111111111")
        self.assertIsNone(info["freeze_authority"])
        self.assertEqual(info["decimals"], 6)
        self.assertEqual(info["supply_ui"], 1000.0)
        self.assertEqual(info["supply_raw"], "1000000000")
        self.assertEqual(info["token_program"], "spl-token")
        self.assertEqual(info["extensions"], ["metadataPointer"])
        self.assertEqual(len(info["largest_accounts"]), 2)
        self.assertEqual(info["largest_accounts"][0]["ui_amount"], 400.0)
        self.assertIsNone(info["concentration_error"])
        self.assertEqual(info["slot"], 310000123)
        self.assertIn("https://rpc.fake.invalid:8899/...", info["source"])
        self.assertIn("getTokenLargestAccounts", info["source"])
        self._assert_no_secrets(json.dumps(info))

    def test_fetch_mint_info_largest_accounts_error_is_redacted(self):
        def fake_urlopen(req, timeout=15.0):
            payload = json.loads(req.data.decode())
            method = payload["method"]
            if method == "getAccountInfo":
                return _rpc_response({
                    "context": {"slot": 42},
                    "value": {
                        "data": {
                            "program": "spl-token",
                            "parsed": {"type": "mint", "info": {"decimals": 9}},
                        }
                    },
                })
            if method == "getTokenSupply":
                return _rpc_response({"value": {"amount": "500", "uiAmountString": "500"}})
            if method == "getTokenLargestAccounts":
                raise urllib.error.HTTPError(
                    self.FAKE_RPC,
                    429,
                    f"Too Many Requests for {self.FAKE_RPC}",
                    {},
                    io.BytesIO(b""),
                )
            raise AssertionError(f"Unexpected RPC method {method}")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            info = solana.fetch_mint_info(self.MINT, rpc_url=self.FAKE_RPC)

        self.assertEqual(info["largest_accounts"], [])
        self.assertIsNotNone(info["concentration_error"])
        self.assertIn("https://rpc.fake.invalid:8899/...", info["concentration_error"])
        self._assert_no_secrets(json.dumps(info))

    def test_fetch_mint_info_account_not_found_and_non_mint(self):
        with mock.patch("urllib.request.urlopen", return_value=_rpc_response({"value": None})):
            with self.assertRaises(LookupError):
                solana.fetch_mint_info(self.MINT, rpc_url=self.FAKE_RPC)

        non_mint = _rpc_response({
            "value": {"data": {"program": "spl-token", "parsed": {"type": "account"}}}
        })
        with mock.patch("urllib.request.urlopen", return_value=non_mint):
            with self.assertRaises(LookupError):
                solana.fetch_mint_info(self.MINT, rpc_url=self.FAKE_RPC)

    def test_fetch_mint_info_rpc_failure_redacts_url_from_exception(self):
        def fake_urlopen(req, timeout=15.0):
            raise RuntimeError(f"Connection failed to {self.FAKE_RPC}")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with self.assertRaises(RuntimeError) as ctx:
                solana.fetch_mint_info(self.MINT, rpc_url=self.FAKE_RPC)

        self._assert_no_secrets(str(ctx.exception))
        self.assertIn("https://rpc.fake.invalid:8899/...", str(ctx.exception))


class TestRpcRedactionInAnalyzeAndHttp(unittest.TestCase):
    MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
    SECRET_PATH = "secret-path-token-abc"
    SECRET_QUERY = "secret-query-key-xyz"
    FAKE_RPC = f"https://rpc.fake.invalid/node/{SECRET_PATH}?api-key={SECRET_QUERY}"

    def _mock_market(self):
        return {
            "name": "USD Coin",
            "symbol": "USDC",
            "price_usd": 1.0,
            "market_cap_usd": 30_000_000_000.0,
            "fdv_usd": 30_000_000_000.0,
            "volume_24h_usd": 1_000_000_000.0,
            "price_change_24h_pct": 0.0,
            "liquidity_usd": 20_000_000.0,
            "pools": [],
            "plan": "degraded",
            "core_listed": False,
            "source": "GeckoTerminal",
            "fetched_at": "2026-12-11T00:00:00+00:00",
            "degraded": True,
            "limitations": [],
        }

    def _assert_no_secret_in_payload(self, serialized: str) -> None:
        self.assertNotIn(self.SECRET_PATH, serialized)
        self.assertNotIn(self.SECRET_QUERY, serialized)
        self.assertNotIn("api-key=", serialized)
        self.assertNotIn(self.FAKE_RPC, serialized)

    def test_analyze_and_http_redact_rpc_url_on_success_and_error(self):
        real_urlopen = urllib.request.urlopen

        def fake_rpc_success(req, timeout=15.0):
            url = req if isinstance(req, str) else req.full_url
            if url.startswith("http://127.0.0.1:"):
                return real_urlopen(req, timeout=timeout)
            method = json.loads(req.data.decode())["method"]
            if method == "getAccountInfo":
                return _rpc_response({
                    "context": {"slot": 1},
                    "value": {
                        "data": {
                            "program": "spl-token",
                            "parsed": {"type": "mint", "info": {"decimals": 6}},
                        }
                    },
                })
            if method == "getTokenSupply":
                return _rpc_response({"value": {"amount": "100", "uiAmountString": "100"}})
            raise RuntimeError(f"429 from {self.FAKE_RPC}")

        with (
            mock.patch.dict(os.environ, {"SOLANA_RPC_URL": self.FAKE_RPC}, clear=True),
            mock.patch.object(analyze_mod.coingecko, "fetch_market", return_value=self._mock_market()),
            mock.patch("urllib.request.urlopen", side_effect=fake_rpc_success),
        ):
            report = analyze_mod.analyze(self.MINT)
            serialized = json.dumps(report)
            self._assert_no_secret_in_payload(serialized)
            self.assertIn("https://rpc.fake.invalid/...", report["onchain"]["source"])

            # Also verify over HTTP /api/analyze
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/analyze?mint={self.MINT}", timeout=5
                ) as resp:
                    self.assertEqual(resp.status, 200)
                    body = resp.read().decode()
                self._assert_no_secret_in_payload(body)
                self.assertIn("https://rpc.fake.invalid/...", json.loads(body)["onchain"]["source"])
            finally:
                server.shutdown()
                server.server_close()

        # Verify RPC failure path also redacts secret URL in analyze() and HTTP response
        def fake_rpc_fail(req, timeout=15.0):
            url = req if isinstance(req, str) else req.full_url
            if url.startswith("http://127.0.0.1:"):
                return real_urlopen(req, timeout=timeout)
            raise urllib.error.HTTPError(
                self.FAKE_RPC,
                503,
                f"Service unavailable at {self.FAKE_RPC}",
                {},
                io.BytesIO(b""),
            )

        with (
            mock.patch.dict(os.environ, {"SOLANA_RPC_URL": self.FAKE_RPC}, clear=True),
            mock.patch.object(analyze_mod.coingecko, "fetch_market", return_value=self._mock_market()),
            mock.patch("urllib.request.urlopen", side_effect=fake_rpc_fail),
        ):
            report_err = analyze_mod.analyze(self.MINT)
            self._assert_no_secret_in_payload(json.dumps(report_err))
            self.assertTrue(any("https://rpc.fake.invalid/..." in e for e in report_err["errors"]))

            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/analyze?mint={self.MINT}", timeout=5
                ) as resp:
                    self.assertEqual(resp.status, 200)
                    body = resp.read().decode()
                self._assert_no_secret_in_payload(body)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
