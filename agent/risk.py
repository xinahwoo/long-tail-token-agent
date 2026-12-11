"""Transparent, rule-based risk scoring.

Every point added to the score is recorded as a red flag with the evidence
value that triggered it, so a reviewer can audit the grade. This module is
pure logic (no I/O) and is covered by unit tests.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Flag:
    code: str
    severity: str  # info | low | medium | high | critical
    points: int
    message: str
    evidence: str


@dataclass
class RiskReport:
    score: int
    grade: str  # Low | Moderate | High | Critical | Unknown
    flags: list[Flag] = field(default_factory=list)
    unverifiable: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "score": self.score,
            "grade": self.grade,
            "flags": [vars(f) for f in self.flags],
            "unverifiable": self.unverifiable,
        }


def grade_for(score: int) -> str:
    if score >= 70:
        return "Critical"
    if score >= 45:
        return "High"
    if score >= 20:
        return "Moderate"
    return "Low"


def concentration_shares(largest_ui_amounts: list[float], total_supply_ui: float) -> dict:
    """Share of supply held by top 1 / 5 / 10 token accounts (0..1).

    Note: largest accounts often include DEX pool / vault accounts, so this
    is an upper bound on holder concentration, not a pure holder metric.
    """
    if total_supply_ui <= 0 or not largest_ui_amounts:
        return {"top1": None, "top5": None, "top10": None}
    amounts = sorted(largest_ui_amounts, reverse=True)

    def share(n: int) -> float:
        return min(1.0, sum(amounts[:n]) / total_supply_ui)

    return {"top1": share(1), "top5": share(5), "top10": share(10)}


def score_token(
    *,
    mint_authority: str | None,
    freeze_authority: str | None,
    concentration: dict,
    liquidity_usd: float | None,
    volume_24h_usd: float | None,
    market_cap_usd: float | None,
    fdv_usd: float | None,
    price_change_24h_pct: float | None,
    unverifiable: list[str] | None = None,
) -> RiskReport:
    flags: list[Flag] = []
    score = 0

    def add(code, severity, points, message, evidence):
        nonlocal score
        score += points
        flags.append(Flag(code, severity, points, message, evidence))

    # --- Authorities -----------------------------------------------------
    if mint_authority:
        add("mint_authority_active", "high", 25,
            "Mint authority is still active: supply can be inflated by the authority holder.",
            f"mintAuthority={mint_authority}")
    if freeze_authority:
        add("freeze_authority_active", "high", 20,
            "Freeze authority is still active: token accounts can be frozen.",
            f"freezeAuthority={freeze_authority}")

    # --- Concentration ---------------------------------------------------
    top1 = concentration.get("top1")
    top10 = concentration.get("top10")
    if top1 is not None:
        if top1 > 0.50:
            add("top1_concentration", "critical", 25,
                "Largest token account holds over half the supply (may include pool/vault accounts).",
                f"top1_share={top1:.1%}")
        elif top1 > 0.30:
            add("top1_concentration", "high", 15,
                "Largest token account holds over 30% of supply (may include pool/vault accounts).",
                f"top1_share={top1:.1%}")
        elif top1 > 0.20:
            add("top1_concentration", "medium", 8,
                "Largest token account holds over 20% of supply (may include pool/vault accounts).",
                f"top1_share={top1:.1%}")
    if top10 is not None and top10 > 0.80:
        add("top10_concentration", "high", 15,
            "Top 10 token accounts hold over 80% of supply (may include pool/vault accounts).",
            f"top10_share={top10:.1%}")
    elif top10 is not None and top10 > 0.60:
        add("top10_concentration", "medium", 8,
            "Top 10 token accounts hold over 60% of supply (may include pool/vault accounts).",
            f"top10_share={top10:.1%}")

    # --- Liquidity -------------------------------------------------------
    if liquidity_usd is not None:
        if liquidity_usd < 10_000:
            add("thin_liquidity", "critical", 20,
                "DEX liquidity under $10k: exits may be impossible without large slippage.",
                f"liquidity_usd=${liquidity_usd:,.0f}")
        elif liquidity_usd < 50_000:
            add("thin_liquidity", "high", 12,
                "DEX liquidity under $50k: high slippage risk.",
                f"liquidity_usd=${liquidity_usd:,.0f}")
        elif liquidity_usd < 250_000:
            add("thin_liquidity", "medium", 5,
                "DEX liquidity under $250k: moderate slippage risk.",
                f"liquidity_usd=${liquidity_usd:,.0f}")

    # --- Volume vs liquidity ---------------------------------------------
    if liquidity_usd and volume_24h_usd is not None and liquidity_usd > 0:
        ratio = volume_24h_usd / liquidity_usd
        if ratio > 5:
            add("volume_liquidity_anomaly", "medium", 8,
                "24h volume is over 5x liquidity: possible wash trading or extreme churn.",
                f"volume/liquidity={ratio:.1f}x")

    # --- FDV vs market cap -----------------------------------------------
    if market_cap_usd and fdv_usd and market_cap_usd > 0:
        ratio = fdv_usd / market_cap_usd
        if ratio > 5:
            add("fdv_mcap_gap", "medium", 8,
                "FDV is over 5x market cap: large future unlock/inflation overhang.",
                f"fdv/mcap={ratio:.1f}x")

    # --- Price move --------------------------------------------------------
    if price_change_24h_pct is not None and abs(price_change_24h_pct) > 50:
        add("extreme_price_move", "medium", 5,
            "Price moved over 50% in 24h: extreme volatility.",
            f"price_change_24h={price_change_24h_pct:+.1f}%")

    score = min(100, score)
    return RiskReport(
        score=score,
        grade=grade_for(score),
        flags=flags,
        unverifiable=list(unverifiable or []),
    )
