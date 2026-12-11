"""CoinGecko market data with an explicit degraded mode.

- With COINGECKO_API_KEY set: CoinGecko API (Demo/Analyst key via
  `x-cg-demo-api-key` header). The key is read from the environment only,
  never hard-coded, never logged, never returned to the client.
- Without a key: falls back to the public GeckoTerminal API (CoinGecko's
  DEX aggregator) and labels the data source + limitation in the result.
  No numbers are fabricated; missing fields stay null and are reported as
  unverifiable by the caller.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

CG_BASE = "https://api.coingecko.com/api/v3"
GT_BASE = "https://api.geckoterminal.com/api/v2"


def _get_json(url: str, headers: dict | None = None, timeout: float = 15.0) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def _f(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def fetch_market(mint: str) -> dict:
    """Return market data dict; raises LookupError if token unknown to source."""
    api_key = os.environ.get("COINGECKO_API_KEY", "").strip()
    if api_key:
        return _fetch_coingecko(mint, api_key)
    return _fetch_geckoterminal(mint)


def _fetch_coingecko(mint: str, api_key: str) -> dict:
    """CoinGecko aggregated data + onchain DEX data, same API key.

    Long-tail tokens may not be listed in /coins/... yet; in that case the
    onchain endpoints (GeckoTerminal data via CoinGecko) still cover them.
    """
    fetched_at = datetime.now(timezone.utc).isoformat()
    headers = {"x-cg-demo-api-key": api_key}
    quoted = urllib.parse.quote(mint)
    limitations: list[str] = []

    coin: dict = {}
    try:
        coin = _get_json(f"{CG_BASE}/coins/solana/contract/{quoted}", headers)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        limitations.append("Token not listed in CoinGecko /coins; using onchain DEX data only.")
    md = coin.get("market_data") or {}

    onchain_attrs: dict = {}
    pools: list[dict] = []
    try:
        onchain = _get_json(
            f"{CG_BASE}/onchain/networks/solana/tokens/{quoted}?include=top_pools", headers
        )
        onchain_attrs = (onchain.get("data") or {}).get("attributes") or {}
        for item in onchain.get("included") or []:
            pa = item.get("attributes") or {}
            if pa.get("reserve_in_usd") is not None:
                pools.append({
                    "name": pa.get("name"),
                    "dex": ((item.get("relationships") or {}).get("dex") or {}).get("data", {}).get("id"),
                    "reserve_in_usd": _f(pa.get("reserve_in_usd")),
                    "volume_24h_usd": _f((pa.get("volume_usd") or {}).get("h24")),
                    "price_change_24h_pct": _f((pa.get("price_change_percentage") or {}).get("h24")),
                })
    except Exception as exc:
        limitations.append(f"CoinGecko onchain DEX data unavailable: {exc}")

    if not coin and not onchain_attrs:
        raise LookupError(f"CoinGecko has no Solana token data for mint {mint}")

    def pick(*values):
        for v in values:
            if v is not None:
                return v
        return None

    return {
        "name": pick(coin.get("name"), onchain_attrs.get("name")),
        "symbol": pick((coin.get("symbol") or "").upper() or None, onchain_attrs.get("symbol")),
        "price_usd": pick(_f((md.get("current_price") or {}).get("usd")), _f(onchain_attrs.get("price_usd"))),
        "market_cap_usd": pick(_f((md.get("market_cap") or {}).get("usd")), _f(onchain_attrs.get("market_cap_usd"))),
        "fdv_usd": pick(_f((md.get("fully_diluted_valuation") or {}).get("usd")), _f(onchain_attrs.get("fdv_usd"))),
        "volume_24h_usd": pick(_f((md.get("total_volume") or {}).get("usd")), _f((onchain_attrs.get("volume_usd") or {}).get("h24"))),
        "price_change_24h_pct": _f(md.get("price_change_percentage_24h")),
        "liquidity_usd": _f(onchain_attrs.get("total_reserve_in_usd")),
        "pools": pools,
        "source": "CoinGecko API /coins/solana/contract + /onchain/networks/solana/tokens (key from COINGECKO_API_KEY env)",
        "fetched_at": fetched_at,
        "degraded": False,
        "limitations": limitations,
    }


def _fetch_geckoterminal(mint: str) -> dict:
    fetched_at = datetime.now(timezone.utc).isoformat()
    token_url = f"{GT_BASE}/networks/solana/tokens/{urllib.parse.quote(mint)}"
    try:
        token = _get_json(token_url)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise LookupError(f"GeckoTerminal has no Solana token for mint {mint}") from exc
        raise
    attrs = (token.get("data") or {}).get("attributes") or {}

    pools: list[dict] = []
    liquidity_total: float | None = None
    try:
        pools_data = _get_json(f"{GT_BASE}/networks/solana/tokens/{urllib.parse.quote(mint)}/pools")
        for item in (pools_data.get("data") or [])[:10]:
            pa = item.get("attributes") or {}
            reserve = _f(pa.get("reserve_in_usd"))
            pools.append({
                "name": pa.get("name"),
                "dex": ((item.get("relationships") or {}).get("dex") or {}).get("data", {}).get("id"),
                "reserve_in_usd": reserve,
                "volume_24h_usd": _f((pa.get("volume_usd") or {}).get("h24")),
                "price_change_24h_pct": _f((pa.get("price_change_percentage") or {}).get("h24")),
            })
            if reserve is not None:
                liquidity_total = (liquidity_total or 0.0) + reserve
    except Exception:
        pools = []  # liquidity stays unverifiable; caller reports it

    top_pool = pools[0] if pools else {}
    return {
        "name": attrs.get("name"),
        "symbol": attrs.get("symbol"),
        "price_usd": _f(attrs.get("price_usd")),
        "market_cap_usd": _f(attrs.get("market_cap_usd")),
        "fdv_usd": _f(attrs.get("fdv_usd")),
        "volume_24h_usd": _f((attrs.get("volume_usd") or {}).get("h24")),
        "price_change_24h_pct": top_pool.get("price_change_24h_pct"),
        "liquidity_usd": _f(attrs.get("total_reserve_in_usd")) or liquidity_total,
        "pools": pools,
        "source": "GeckoTerminal public API (CoinGecko DEX aggregator) — DEGRADED MODE: COINGECKO_API_KEY not set",
        "fetched_at": fetched_at,
        "degraded": True,
        "limitations": [
            "No CoinGecko API key configured; using GeckoTerminal public endpoints (rate-limited).",
            "Liquidity = sum of reserves across top pools returned by GeckoTerminal, not total market liquidity.",
        ],
    }
