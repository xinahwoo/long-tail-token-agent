#!/usr/bin/env python3
"""Solana Token Due-Diligence Agent — stdlib-only HTTP server.

Run:  python3 app.py            (http://127.0.0.1:8765)
Env:  COINGECKO_PRO_API_KEY   optional; Analyst/Pro API (pro-api.coingecko.com)
      COINGECKO_DEMO_API_KEY  optional; Demo API (api.coingecko.com)
      COINGECKO_API_KEY       legacy key; uses COINGECKO_API_PLAN
                              ("pro" / "analyst" or default "demo")
      COINGECKO_API_PLAN      optional plan selector for legacy COINGECKO_API_KEY
      (Without a CoinGecko key, runs in clearly labelled degraded mode via GeckoTerminal)
      SOLANA_RPC_URL          optional; defaults to public mainnet-beta RPC
      PORT                    optional; default 8765
"""
from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from agent import coingecko, solana
from agent.analyze import analyze, sample_report

STATIC = Path(__file__).parent / "static"
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # keep console quiet; never log keys
        pass

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            try:
                status = coingecko.get_status()
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=500)
                return
            self._send_json({"ok": True, **status})
            return
        if parsed.path == "/api/analyze":
            params = parse_qs(parsed.query)
            if params.get("sample", ["0"])[0] == "1":
                self._send_json(sample_report())
                return
            try:
                coingecko.get_status()
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=500)
                return
            mint = params.get("mint", [""])[0]
            try:
                self._send_json(analyze(mint))
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)
            except Exception as exc:  # never leak internals beyond message
                self._send_json(
                    {"error": f"Analysis failed: {solana.redact_text(str(exc))}"},
                    status=502,
                )
            return
        # static files
        name = "index.html" if parsed.path in ("/", "") else parsed.path.lstrip("/")
        target = (STATIC / name).resolve()
        if STATIC.resolve() not in target.parents and target != STATIC.resolve():
            self._send_json({"error": "not found"}, status=404)
            return
        if not target.is_file():
            self._send_json({"error": "not found"}, status=404)
            return
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPES.get(target.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8765"))
    try:
        status = coingecko.get_status()
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        sys.exit(1)
    mode_labels = {
        "pro": "CoinGecko Pro/Analyst API (pro-api.coingecko.com)",
        "demo": "CoinGecko Demo API (api.coingecko.com)",
        "degraded": "DEGRADED (GeckoTerminal public, no CoinGecko key)",
    }
    mode = mode_labels[status["coingecko_plan"]]
    print(f"Solana Token Due-Diligence Agent on http://127.0.0.1:{port}  mode={mode}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
