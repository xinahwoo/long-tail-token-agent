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
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

DEFAULT_RPC = "https://api.mainnet.solana.com"
_BASE58_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s'\"<>()]+")


def is_valid_mint(address: str) -> bool:
    return bool(_BASE58_RE.match(address.strip()))


def redact_rpc_url(rpc_url: str) -> str:
    """Return scheme + host (with generic '/...' if non-root path), stripping secrets."""
    raw = (rpc_url or "").strip()
    if not raw:
        return ""
    parts = urllib.parse.urlsplit(raw)
    if not parts.scheme or not parts.netloc:
        return "<redacted-rpc-url>"
    host = parts.netloc.rsplit("@", 1)[-1]
    if not host:
        return "<redacted-rpc-url>"
    base = f"{parts.scheme}://{host}"
    if parts.path and parts.path != "/":
        return f"{base}/..."
    return base


def redact_text(text: str, rpc_url: str | None = None) -> str:
    """Scrub RPC URLs, credentials, query strings, and non-root paths from text."""
    if not text:
        return text
    candidates = []
    if rpc_url:
        candidates.append(rpc_url.strip())
    env_rpc = (os.environ.get("SOLANA_RPC_URL") or "").strip()
    if env_rpc and env_rpc not in candidates:
        candidates.append(env_rpc)

    sanitized = text
    for url in candidates:
        if url:
            sanitized = sanitized.replace(url, redact_rpc_url(url))

    def _replace_url(match: re.Match[str]) -> str:
        token = match.group(0)
        suffix = ""
        while token and token[-1] in ".,;:" and not token.endswith("/..."):
            suffix = token[-1] + suffix
            token = token[:-1]
        return redact_rpc_url(token) + suffix

    sanitized = _URL_IN_TEXT_RE.sub(_replace_url, sanitized)

    for url in candidates:
        if not url:
            continue
        parts = urllib.parse.urlsplit(url)
        if parts.query:
            sanitized = sanitized.replace(parts.query, "<redacted>")
        if parts.path and parts.path != "/":
            sanitized = sanitized.replace(parts.path, "/...")
        if parts.password:
            sanitized = sanitized.replace(parts.password, "<redacted>")
    return sanitized


def _rpc(method: str, params: list, rpc_url: str, timeout: float = 15.0) -> dict:
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(
        rpc_url, data=payload, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            redact_text(f"Solana RPC {method} HTTP {exc.code}: {exc.reason}", rpc_url)
        ) from None
    except Exception as exc:
        raise RuntimeError(
            redact_text(f"Solana RPC {method} failed: {exc}", rpc_url)
        ) from None
    if "error" in body:
        raise RuntimeError(redact_text(f"Solana RPC {method} error: {body['error']}", rpc_url))
    return body["result"]


def _ui_amount(value: dict) -> float | None:
    raw = value.get("uiAmountString", value.get("uiAmount"))
    try:
        return float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def fetch_mint_info(mint: str, rpc_url: str | None = None) -> dict:
    """Mint/freeze authority, decimals, supply; largest accounts best-effort."""
    rpc_url = (rpc_url or os.environ.get("SOLANA_RPC_URL") or "").strip() or DEFAULT_RPC
    redacted_rpc = redact_rpc_url(rpc_url)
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
            f"({redact_text(str(exc), rpc_url)}). Solana public RPC disables this method; set "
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
        "source": f"Solana JSON-RPC ({redacted_rpc}) getAccountInfo/getTokenSupply"
                  + ("/getTokenLargestAccounts" if largest else ""),
        "fetched_at": fetched_at,
        "slot": (account.get("context") or {}).get("slot"),
    }
