"""CoinGecko market data with Analyst/Pro, Demo, and degraded modes.

Environment variable resolution order:
1. COINGECKO_PRO_API_KEY  -> Pro/Analyst API (pro-api.coingecko.com,
                             header `x-cg-pro-api-key`)
2. COINGECKO_DEMO_API_KEY -> Demo API (api.coingecko.com,
                             header `x-cg-demo-api-key`)
3. COINGECKO_API_KEY      -> Legacy variable; uses COINGECKO_API_PLAN
                             ("pro" / "analyst" -> Pro, "demo" or unset -> Demo)
4. None set               -> Degraded mode via public GeckoTerminal API

Keys are read from the environment only — never hard-coded, logged, or
returned to the client. Missing fields stay null and are reported as
unverifiable by the caller.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone

CG_PRO_BASE = "https://pro-api.coingecko.com/api/v3"
CG_DEMO_BASE = "https://api.coingecko.com/api/v3"
CG_PRO_HEADER = "x-cg-pro-api-key"
CG_DEMO_HEADER = "x-cg-demo-api-key"
GT_BASE = "https://api.geckoterminal.com/api/v2"


@dataclass(frozen=True)
class CoinGeckoConfig:
    """Resolved CoinGecko API plan and connection settings."""

    plan: str  # "pro" | "demo" | "degraded"
    base_url: str
    header_name: str | None
    api_key: str | None = field(default=None, repr=False)
    env_var: str | None = None

    @property
    def is_configured(self) -> bool:
        return self.api_key is not None and self.plan in ("pro", "demo")

    def auth_headers(self) -> dict[str, str]:
        if self.is_configured and self.header_name and self.api_key:
            return {self.header_name: self.api_key}
        return {}


def resolve_coingecko_config(env: Mapping[str, str] | None = None) -> CoinGeckoConfig:
    """Resolve CoinGecko plan, base URL, and header from environment variables."""
    source_env = os.environ if env is None else env

    pro_key = (source_env.get("COINGECKO_PRO_API_KEY") or "").strip()
    if pro_key:
        return CoinGeckoConfig(
            plan="pro",
            base_url=CG_PRO_BASE,
            header_name=CG_PRO_HEADER,
            api_key=pro_key,
            env_var="COINGECKO_PRO_API_KEY",
        )

    demo_key = (source_env.get("COINGECKO_DEMO_API_KEY") or "").strip()
    if demo_key:
        return CoinGeckoConfig(
            plan="demo",
            base_url=CG_DEMO_BASE,
            header_name=CG_DEMO_HEADER,
            api_key=demo_key,
            env_var="COINGECKO_DEMO_API_KEY",
        )

    legacy_key = (source_env.get("COINGECKO_API_KEY") or "").strip()
    if legacy_key:
        raw_plan = (source_env.get("COINGECKO_API_PLAN") or "").strip()
        normalized = raw_plan.lower()
        if normalized in ("pro", "analyst"):
            return CoinGeckoConfig(
                plan="pro",
                base_url=CG_PRO_BASE,
                header_name=CG_PRO_HEADER,
                api_key=legacy_key,
                env_var="COINGECKO_API_KEY",
            )
        if normalized in ("", "demo"):
            return CoinGeckoConfig(
                plan="demo",
                base_url=CG_DEMO_BASE,
                header_name=CG_DEMO_HEADER,
                api_key=legacy_key,
                env_var="COINGECKO_API_KEY",
            )
        raise ValueError(
            f"Invalid COINGECKO_API_PLAN {raw_plan!r}: expected 'pro', 'analyst', or 'demo'."
        )

    return CoinGeckoConfig(
        plan="degraded",
        base_url=GT_BASE,
        header_name=None,
        api_key=None,
        env_var=None,
    )


def get_status(env: Mapping[str, str] | None = None) -> dict:
    """Return non-secret status metadata describing the active CoinGecko mode."""
    cfg = resolve_coingecko_config(env)
    mode_map = {
        "pro": "coingecko-pro",
        "demo": "coingecko-demo",
        "degraded": "degraded-geckoterminal",
    }
    return {
        "coingecko_key_configured": cfg.is_configured,
        "coingecko_plan": cfg.plan,
        "mode": mode_map[cfg.plan],
    }


def _get_json(url: str, headers: dict | None = None, timeout: float = 15.0) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def _f(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _pick(*values):
    for v in values:
        if v is not None:
            return v
    return None


def _parse_pools(items: list[dict], limit: int = 10) -> list[dict]:
    """Parse pool entries from CoinGecko onchain or GeckoTerminal responses."""
    pools: list[dict] = []
    for item in items:
        if len(pools) >= limit:
            break
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type is not None and item_type != "pool":
            continue
        pa = item.get("attributes") or {}
        pools.append({
            "name": pa.get("name"),
            "dex": (((item.get("relationships") or {}).get("dex") or {}).get("data") or {}).get("id"),
            "reserve_in_usd": _f(pa.get("reserve_in_usd")),
            "volume_24h_usd": _f((pa.get("volume_usd") or {}).get("h24")),
            "price_change_24h_pct": _f((pa.get("price_change_percentage") or {}).get("h24")),
        })
    return pools


def fetch_market(mint: str, env: Mapping[str, str] | None = None) -> dict:
    """Return market data dict; raises LookupError if token unknown to source."""
    cfg = resolve_coingecko_config(env)
    if cfg.is_configured:
        return _fetch_coingecko(mint, cfg)
    return _fetch_geckoterminal(mint)


def _fetch_coingecko(mint: str, config: CoinGeckoConfig) -> dict:
    """CoinGecko aggregated data + onchain DEX token/pool data."""
    fetched_at = datetime.now(timezone.utc).isoformat()
    headers = config.auth_headers()
    quoted = urllib.parse.quote(mint)
    limitations: list[str] = []

    plan_label = (
        "CoinGecko Pro/Analyst API (pro-api.coingecko.com)"
        if config.plan == "pro"
        else "CoinGecko Demo API (api.coingecko.com)"
    )

    coin: dict = {}
    core_listed = False
    try:
        coin = _get_json(f"{config.base_url}/coins/solana/contract/{quoted}", headers)
        core_listed = True
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            limitations.append(
                "Token not listed in CoinGecko /coins; using CoinGecko onchain DEX data only."
            )
        elif exc.code in (401, 403):
            raise RuntimeError(
                f"{plan_label} authentication/authorization failed (HTTP {exc.code}); "
                f"verify the API key in {config.env_var} matches the configured plan."
            ) from exc
        else:
            raise
    md = coin.get("market_data") or {}

    onchain_attrs: dict = {}
    included_pools: list[dict] = []
    onchain_token_found = False
    onchain_404 = False
    onchain_error: str | None = None
    try:
        onchain = _get_json(
            f"{config.base_url}/onchain/networks/solana/tokens/{quoted}?include=top_pools",
            headers,
        )
        onchain_attrs = (onchain.get("data") or {}).get("attributes") or {}
        onchain_token_found = bool(onchain_attrs)
        included_pools = _parse_pools(onchain.get("included") or [])
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            onchain_404 = True
            limitations.append("Token not found in CoinGecko onchain Solana tokens.")
        elif exc.code in (401, 403):
            if not coin:
                raise RuntimeError(
                    f"{plan_label} authentication/authorization failed (HTTP {exc.code}); "
                    f"verify the API key in {config.env_var} matches the configured plan."
                ) from exc
            onchain_error = (
                f"CoinGecko onchain DEX data unauthorized (HTTP {exc.code}); verify plan access."
            )
            limitations.append(onchain_error)
        else:
            onchain_error = f"CoinGecko onchain DEX data unavailable (HTTP {exc.code})."
            limitations.append(onchain_error)
    except Exception as exc:
        onchain_error = f"CoinGecko onchain DEX data unavailable: {exc}"
        limitations.append(onchain_error)

    pools = included_pools
    pools_endpoint_used = False
    if not onchain_404 and onchain_attrs and (config.plan == "pro" or not included_pools):
        try:
            pools_resp = _get_json(
                f"{config.base_url}/onchain/networks/solana/tokens/{quoted}/pools",
                headers,
            )
            endpoint_pools = _parse_pools(pools_resp.get("data") or [])
            if endpoint_pools:
                pools = endpoint_pools
                pools_endpoint_used = True
        except Exception as exc:
            if not included_pools:
                limitations.append(f"CoinGecko onchain pools endpoint unavailable: {exc}")

    if not coin and not onchain_attrs:
        if onchain_error:
            raise RuntimeError(onchain_error)
        raise LookupError(f"CoinGecko has no Solana token data for mint {mint}")

    total_reserve = _f(onchain_attrs.get("total_reserve_in_usd"))
    pool_reserves = [p["reserve_in_usd"] for p in pools if p.get("reserve_in_usd") is not None]
    summed_liquidity = sum(pool_reserves) if pool_reserves else None
    if total_reserve is not None:
        liquidity_usd = total_reserve
    elif summed_liquidity is not None:
        liquidity_usd = summed_liquidity
        limitations.append(
            "DEX liquidity = sum of reserves across top pools returned by CoinGecko onchain API, "
            "not total market liquidity."
        )
    else:
        liquidity_usd = None

    top_pool = pools[0] if pools else {}
    endpoints_used: list[str] = []
    if core_listed:
        endpoints_used.append("/coins/solana/contract")
    if onchain_token_found:
        endpoints_used.append("/onchain/networks/solana/tokens")
    if pools_endpoint_used:
        endpoints_used.append("/onchain/networks/solana/tokens/pools")

    return {
        "name": _pick(coin.get("name"), onchain_attrs.get("name")),
        "symbol": _pick((coin.get("symbol") or "").upper() or None, onchain_attrs.get("symbol")),
        "price_usd": _pick(
            _f((md.get("current_price") or {}).get("usd")),
            _f(onchain_attrs.get("price_usd")),
        ),
        "market_cap_usd": _pick(
            _f((md.get("market_cap") or {}).get("usd")),
            _f(onchain_attrs.get("market_cap_usd")),
        ),
        "fdv_usd": _pick(
            _f((md.get("fully_diluted_valuation") or {}).get("usd")),
            _f(onchain_attrs.get("fdv_usd")),
        ),
        "volume_24h_usd": _pick(
            _f((md.get("total_volume") or {}).get("usd")),
            _f((onchain_attrs.get("volume_usd") or {}).get("h24")),
        ),
        "price_change_24h_pct": _pick(
            _f(md.get("price_change_percentage_24h")),
            top_pool.get("price_change_24h_pct"),
        ),
        "liquidity_usd": liquidity_usd,
        "pools": pools,
        "plan": config.plan,
        "core_listed": core_listed,
        "source": f"{plan_label} {' + '.join(endpoints_used)} (key from {config.env_var})",
        "fetched_at": fetched_at,
        "degraded": False,
        "limitations": limitations,
    }


def _fetch_geckoterminal(mint: str) -> dict:
    fetched_at = datetime.now(timezone.utc).isoformat()
    quoted = urllib.parse.quote(mint)
    token_url = f"{GT_BASE}/networks/solana/tokens/{quoted}"
    try:
        token = _get_json(token_url)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise LookupError(f"GeckoTerminal has no Solana token for mint {mint}") from exc
        raise
    attrs = (token.get("data") or {}).get("attributes") or {}

    pools: list[dict] = []
    try:
        pools_data = _get_json(f"{GT_BASE}/networks/solana/tokens/{quoted}/pools")
        pools = _parse_pools(pools_data.get("data") or [], limit=10)
    except Exception:
        pools = []  # liquidity stays unverifiable; caller reports it

    total_reserve = _f(attrs.get("total_reserve_in_usd"))
    pool_reserves = [p["reserve_in_usd"] for p in pools if p.get("reserve_in_usd") is not None]
    summed_liquidity = sum(pool_reserves) if pool_reserves else None
    liquidity_usd = _pick(total_reserve, summed_liquidity)
    limitations = [
        "No CoinGecko API key configured (set COINGECKO_PRO_API_KEY for Analyst/Pro or COINGECKO_DEMO_API_KEY for Demo); using GeckoTerminal public endpoints (rate-limited).",
    ]
    if total_reserve is None and summed_liquidity is not None:
        limitations.append(
            "Liquidity = sum of reserves across top pools returned by GeckoTerminal, not total market liquidity."
        )

    top_pool = pools[0] if pools else {}
    return {
        "name": attrs.get("name"),
        "symbol": attrs.get("symbol"),
        "price_usd": _f(attrs.get("price_usd")),
        "market_cap_usd": _f(attrs.get("market_cap_usd")),
        "fdv_usd": _f(attrs.get("fdv_usd")),
        "volume_24h_usd": _f((attrs.get("volume_usd") or {}).get("h24")),
        "price_change_24h_pct": top_pool.get("price_change_24h_pct"),
        "liquidity_usd": liquidity_usd,
        "pools": pools,
        "plan": "degraded",
        "core_listed": False,
        "source": "GeckoTerminal public API (CoinGecko DEX aggregator) — DEGRADED MODE: no CoinGecko API key configured",
        "fetched_at": fetched_at,
        "degraded": True,
        "limitations": limitations,
    }
