"""Read-only Solana JSON-RPC client (public endpoint, no keys, no signing).

Important platform limitation (verified 2026-12-11): Solana's official
public RPC endpoints disable `getTokenLargestAccounts` (always HTTP 429).
Authority/supply checks work on the public endpoint; holder concentration
requires a third-party RPC provider via SOLANA_RPC_URL. When unavailable,
concentration is reported as unverifiable rather than guessed.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from datetime import datetime, timezone

DEFAULT_RPC = "https://api.mainnet.solana.com"
_BASE58_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def is_valid_mint(address: str) -> bool:
    return bool(_BASE58_RE.match(address.strip()))


def _rpc(method: str, params: list, rpc_url: str, timeout: float = 15.0) -> dict:
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(
        rpc_url, data=payload, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode())
    if "error" in body:
        raise RuntimeError(f"Solana RPC {method} error: {body['error']}")
    return body["result"]


def _ui_amount(value: dict) -> float | None:
    raw = value.get("uiAmountString", value.get("uiAmount"))
    try:
        return float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def fetch_mint_info(mint: str, rpc_url: str | None = None) -> dict:
    """Mint/freeze authority, decimals, supply; largest accounts best-effort."""
    rpc_url = rpc_url or os.environ.get("SOLANA_RPC_URL", DEFAULT_RPC)
    fetched_at = datetime.now(timezone.utc).isoformat()

    account = _rpc(
        "getAccountInfo",
        [mint, {"encoding": "jsonParsed", "commitment": "finalized"}],
        rpc_url,
    )
    value = account.get("value")
    if not value:
        raise LookupError(f"Mint account not found on Solana mainnet: {mint}")
    data = value.get("data")
    parsed = data.get("parsed") if isinstance(data, dict) else None
    if not parsed or parsed.get("type") != "mint":
        raise LookupError(
            f"Account is not a parsed SPL mint (type={parsed.get('type') if parsed else None!r}): {mint}"
        )
    info = parsed.get("info") or {}

    supply_result = _rpc("getTokenSupply", [mint, {"commitment": "finalized"}], rpc_url)
    supply = supply_result.get("value") or {}

    largest: list[dict] = []
    concentration_error: str | None = None
    try:
        largest_result = _rpc(
            "getTokenLargestAccounts", [mint, {"commitment": "finalized"}], rpc_url
        )
        largest = [
            {"address": a.get("address"), "ui_amount": _ui_amount(a)}
            for a in (largest_result.get("value") or [])
        ]
    except Exception as exc:
        concentration_error = (
            "getTokenLargestAccounts unavailable on this RPC endpoint "
            f"({exc}). Solana public RPC disables this method; set "
            "SOLANA_RPC_URL to a provider that supports it."
        )

    return {
        "mint": mint,
        "mint_authority": info.get("mintAuthority"),
        "freeze_authority": info.get("freezeAuthority"),
        "decimals": info.get("decimals"),
        "supply_ui": _ui_amount(supply),
        "supply_raw": supply.get("amount"),
        "token_program": data.get("program"),
        "extensions": [e.get("extension") for e in (info.get("extensions") or []) if isinstance(e, dict)],
        "largest_accounts": largest,
        "concentration_error": concentration_error,
        "source": f"Solana JSON-RPC ({rpc_url}) getAccountInfo/getTokenSupply"
                  + ("/getTokenLargestAccounts" if largest else ""),
        "fetched_at": fetched_at,
        "slot": (account.get("context") or {}).get("slot"),
    }
