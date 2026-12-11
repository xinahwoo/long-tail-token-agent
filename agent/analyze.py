"""Orchestrates market + on-chain data into an evidence-linked report."""
from __future__ import annotations

from datetime import datetime, timezone

from . import coingecko, solana
from .risk import concentration_shares, score_token

DISCLAIMER = (
    "Risk due-diligence only. This is not financial advice and not a "
    "buy/sell recommendation. Verify every figure at its source before acting."
)

_MARKET_FIELD_LABELS = (
    ("price_usd", "Price (price_usd)"),
    ("market_cap_usd", "Market cap (market_cap_usd)"),
    ("fdv_usd", "FDV (fdv_usd)"),
    ("volume_24h_usd", "24h volume (volume_24h_usd)"),
    ("price_change_24h_pct", "24h price change (price_change_24h_pct)"),
    ("liquidity_usd", "DEX pool liquidity"),
)


def analyze(mint: str) -> dict:
    mint = mint.strip()
    if not solana.is_valid_mint(mint):
        raise ValueError("Invalid Solana mint address (expected base58, 32–44 chars).")

    unverifiable: list[str] = []
    errors: list[str] = []

    onchain = None
    try:
        onchain = solana.fetch_mint_info(mint)
    except Exception as exc:  # RPC down / not a mint / rate limited
        errors.append(f"Solana RPC: {solana.redact_text(str(exc))}")
        unverifiable += [
            "Mint/freeze authority (Solana RPC unavailable or account not a mint)",
            "Holder concentration (Solana RPC unavailable)",
        ]

    market = None
    try:
        market = coingecko.fetch_market(mint)
    except Exception as exc:
        errors.append(f"Market data: {exc}")
        unverifiable += [
            "Price / market cap / FDV (token not found or market API unavailable)",
            "DEX liquidity (market API unavailable)",
        ]

    concentration = {"top1": None, "top5": None, "top10": None}
    if onchain:
        amounts = [a["ui_amount"] for a in onchain["largest_accounts"] if a["ui_amount"] is not None]
        concentration = concentration_shares(amounts, onchain["supply_ui"] or 0)
        if concentration["top1"] is None:
            unverifiable.append(
                "Holder concentration: " + (onchain.get("concentration_error") or "supply/largest accounts unavailable")
            )
    if market:
        for field, label in _MARKET_FIELD_LABELS:
            if market.get(field) is None:
                unverifiable.append(f"{label} (not in market-data response)")
    if market and market.get("degraded"):
        unverifiable.append("CoinGecko aggregated market data (no API key; GeckoTerminal fallback used)")
    elif market and market.get("core_listed") is False:
        unverifiable.append(
            "CoinGecko core /coins listing (token not listed in /coins; CoinGecko onchain DEX data used)"
        )

    report = score_token(
        mint_authority=onchain["mint_authority"] if onchain else None,
        freeze_authority=onchain["freeze_authority"] if onchain else None,
        concentration=concentration,
        liquidity_usd=market.get("liquidity_usd") if market else None,
        volume_24h_usd=market.get("volume_24h_usd") if market else None,
        market_cap_usd=market.get("market_cap_usd") if market else None,
        fdv_usd=market.get("fdv_usd") if market else None,
        price_change_24h_pct=market.get("price_change_24h_pct") if market else None,
        unverifiable=unverifiable,
    )
    # If we have neither data source, a numeric grade would be misleading.
    if onchain is None and market is None:
        report.grade = "Unknown"

    return {
        "mint": mint,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "disclaimer": DISCLAIMER,
        "market": market,
        "onchain": onchain,
        "concentration": concentration,
        "risk": report.to_dict(),
        "errors": errors,
    }


def sample_report() -> dict:
    """Explicitly-labelled fixture for UI/demo when offline. NOT live data."""
    concentration = concentration_shares([420_000, 180_000, 90_000, 60_000, 40_000], 1_000_000)
    report = score_token(
        mint_authority="SampleAuthority1111111111111111111111111",
        freeze_authority=None,
        concentration=concentration,
        liquidity_usd=38_000,
        volume_24h_usd=210_000,
        market_cap_usd=1_200_000,
        fdv_usd=9_600_000,
        price_change_24h_pct=64.0,
        unverifiable=["SAMPLE MODE: all figures are fixture data, not live."],
    )
    return {
        "mint": "SAMPLE1111111111111111111111111111111111",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "disclaimer": DISCLAIMER,
        "sample": True,
        "market": {
            "name": "Sample Token", "symbol": "SAMPLE", "price_usd": 0.0012,
            "market_cap_usd": 1_200_000, "fdv_usd": 9_600_000,
            "volume_24h_usd": 210_000, "price_change_24h_pct": 64.0,
            "liquidity_usd": 38_000, "pools": [],
            "plan": "sample",
            "source": "SAMPLE FIXTURE (not live data)",
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "degraded": True,
            "limitations": ["Sample mode: numbers are illustrative fixtures only."],
        },
        "onchain": {
            "mint": "SAMPLE1111111111111111111111111111111111",
            "mint_authority": "SampleAuthority1111111111111111111111111",
            "freeze_authority": None, "decimals": 6, "supply_ui": 1_000_000,
            "largest_accounts": [], "source": "SAMPLE FIXTURE (not live data)",
            "fetched_at": datetime.now(timezone.utc).isoformat(), "slot": None,
        },
        "concentration": concentration,
        "risk": report.to_dict(),
        "errors": [],
    }
