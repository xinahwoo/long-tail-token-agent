# Solana Token Due-Diligence Agent

Built for the **Long Tail: AI Agents with CoinGecko Data** hackathon (Superteam Earn, AI Agents track).

**Project page:** https://xinahwoo.github.io/long-tail-token-agent/
**Demo video:** https://www.youtube.com/watch?v=OCcWIDzzKSA

Paste a Solana mint address and the agent produces an evidence-linked risk
report: mint/freeze authority and holder concentration from Solana on-chain
data, plus price, market cap, FDV, volume and DEX pool liquidity from
CoinGecko data. Every figure carries its source and fetch timestamp; anything
that cannot be verified is listed explicitly instead of guessed.

**This is a risk due-diligence tool, not financial advice. It never gives
buy/sell recommendations, holds no keys, and signs no transactions.**


## Screenshots

![Agent home and mint input](docs/assets/demo-home.png)

![BONK live report with market, liquidity and on-chain authority checks](docs/assets/demo-bonk-report.png)

![Sample Critical risk report with evidence-linked red flags](docs/assets/demo-sample-critical.png)

Market and DEX data attribution: **Powered by [CoinGecko API](https://www.coingecko.com/en/api)**. Degraded-mode DEX data is provided by GeckoTerminal, CoinGecko's DEX aggregator.

## How CoinGecko data is used (core integration)

Environment variables are resolved in order (keys are read from the environment only — never hard-coded, logged, or returned to the browser):

1. **`COINGECKO_PRO_API_KEY` (Analyst/Pro plan — recommended for hackathon):**
   Calls `https://pro-api.coingecko.com/api/v3` with the `x-cg-pro-api-key`
   header:
   - `GET /coins/solana/contract/{mint}` for core aggregated price, market cap,
     FDV, 24h volume, and 24h price change.
   - `GET /onchain/networks/solana/tokens/{mint}?include=top_pools` and
     `GET /onchain/networks/solana/tokens/{mint}/pools` for onchain token
     metrics, DEX pool liquidity, per-pool reserves, and long-tail tokens not
     yet listed in `/coins`.
2. **`COINGECKO_DEMO_API_KEY` (Demo plan, optional):**
   Calls `https://api.coingecko.com/api/v3` with the `x-cg-demo-api-key`
   header using the same core + onchain token endpoints (calling `/pools`
   if `top_pools` are not returned in `included`).
3. **`COINGECKO_API_KEY` (legacy compatibility):**
   Honored when neither explicit variable above is set. Defaults to Demo
   unless `COINGECKO_API_PLAN=pro` or `COINGECKO_API_PLAN=analyst` is also set
   (which routes to `pro-api.coingecko.com` with `x-cg-pro-api-key`).
4. **Degraded mode (no key configured):**
   Falls back to the public GeckoTerminal API (CoinGecko's DEX aggregator):
   `GET https://api.geckoterminal.com/api/v2/networks/solana/tokens/{mint}` and
   `.../pools` for price, FDV/market cap, volume, and per-pool reserves (summed
   as DEX liquidity). The UI and API response label this mode and its
   limitations clearly. No data is fabricated; missing fields stay `null` and
   are reported under "Could not verify".
5. A clearly labelled **sample mode** (`/api/analyze?sample=1`) returns
   fixture data for offline demos; it is marked SAMPLE everywhere.

## How Solana data is used

Read-only JSON-RPC against a public mainnet endpoint (override with
`SOLANA_RPC_URL`):

- `getAccountInfo` (jsonParsed) → mint authority, freeze authority, decimals
- `getTokenSupply` → total supply
- `getTokenLargestAccounts` → top token accounts, used for top-1/5/10
  concentration shares (caveat shown in UI: largest accounts may include
  DEX pool/vault accounts, so this is an upper bound on holder concentration)

## Risk scoring

Transparent rule-based score (0–100) in `agent/risk.py`; every point is a
named red flag with the evidence value that triggered it:

| Signal | Points |
|---|---|
| Mint authority active | +25 |
| Freeze authority active | +20 |
| Top-1 account > 50% / 30% / 20% of supply | +25 / +15 / +8 |
| Top-10 accounts > 80% / 60% | +15 / +8 |
| DEX liquidity < $10k / $50k / $250k | +20 / +12 / +5 |
| 24h volume > 5× liquidity (wash-trading heuristic) | +8 |
| FDV > 5× market cap (unlock overhang) | +8 |
| \|24h price change\| > 50% | +5 |

Grades: Low <20, Moderate 20–44, High 45–69, Critical ≥70.
If neither data source responds, grade is `Unknown` rather than a
misleading number.

## Run it

Requires Python 3.10+. No third-party dependencies (standard library only).

```bash
cd long-tail-token-agent
python3 app.py                                      # http://127.0.0.1:8765  (degraded mode)
COINGECKO_PRO_API_KEY=your_key python3 app.py       # Analyst/Pro mode (pro-api.coingecko.com)
COINGECKO_DEMO_API_KEY=your_key python3 app.py      # Demo mode (api.coingecko.com)
PORT=9000 python3 app.py                            # custom port
```

API:

```bash
curl 'http://127.0.0.1:8765/api/health'
curl 'http://127.0.0.1:8765/api/analyze?mint=EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v'
curl 'http://127.0.0.1:8765/api/analyze?sample=1'
```

Tests:

```bash
python3 -m unittest discover -s tests -v
```

Docker (optional):

```bash
docker build -t token-agent . && docker run --rm -p 8765:8765 -e COINGECKO_PRO_API_KEY token-agent
```

## Project layout

```
app.py                  stdlib HTTP server + JSON API
agent/coingecko.py      CoinGecko Pro/Demo API + GeckoTerminal degraded fallback
agent/solana.py         read-only Solana JSON-RPC client
agent/risk.py           pure risk-scoring logic (unit-tested)
agent/analyze.py        orchestration + labelled sample fixture
static/                 vanilla JS web UI
docs/index.html         static judge-facing landing page (GitHub Pages)
Dockerfile              containerized local runner
tests/test_risk.py      unit tests for risk scoring and validation
tests/test_coingecko.py unit tests for CoinGecko plan/host/header/parsing (mocked)
tests/test_solana.py    unit tests for Solana RPC parsing and URL redaction
DEMO_SCRIPT.md          3-minute demo walkthrough
SUBMISSION_DRAFT.md     Superteam submission copy (draft)
```

## Limitations

- **Holder concentration needs a third-party RPC.** Solana's official public
  RPC endpoints disable `getTokenLargestAccounts` (always HTTP 429, verified
  2026-12-11). Authority/supply checks work on the public endpoint; set
  `SOLANA_RPC_URL` to a provider that supports the method (e.g. a free
  Helius/QuickNode endpoint) to enable concentration. Until then the report
  lists concentration under "Could not verify" with the reason.
- Public Solana RPC and keyless GeckoTerminal endpoints are rate-limited
  (GeckoTerminal keyless ≈5 calls/min per current CoinGecko docs); a
  CoinGecko Demo or Analyst/Pro key raises rate limits and accesses the
  authenticated `/onchain/...` token/pool endpoints on CoinGecko directly.
- Concentration uses largest *token accounts*, which include pool/vault
  accounts; it is an upper bound, not a verified holder list.
- When `total_reserve_in_usd` is absent, liquidity sums reserves of the top
  pools returned by CoinGecko onchain / GeckoTerminal; it is not total market
  liquidity.
- The rule set is a heuristic screen, not a security audit. A Low grade is
  not a safety guarantee; contract-level risks (transfer hooks, tax logic,
  upgrade authority of related programs) are out of scope.
- Token-2022 mints with extensions may parse differently; authority fields
  are still reported when present.

## AI collaboration disclosure

This project was built with AI assistance (code generation, research, and
drafting) under human direction. Risk rules and thresholds are documented above
so judges can audit the logic without trusting the model.

Pre-submission checklist for the human submitter:
- [ ] Review all code changes, configuration, and documentation
- [ ] Run the full unit test suite (`python3 -m unittest discover -s tests -v`)
- [ ] Verify live runs with your CoinGecko Analyst/Pro key before recording/submitting
