# Superteam Submission Draft — Long Tail (AI Agents track)

> Draft for human review/editing before submitting. Replace bracketed items.

## Project name
Solana Token Due-Diligence Agent

## One-liner
Paste a Solana mint address; get an evidence-linked risk report combining
CoinGecko market data with on-chain mint/freeze authority and holder
concentration — every figure sourced and timestamped, no buy/sell advice.

## What it does
- Market data via CoinGecko Analyst/Pro API (`https://pro-api.coingecko.com/api/v3`,
  header `x-cg-pro-api-key`) combining core `/coins/solana/contract/{mint}`
  (price, market cap, FDV, 24h volume and price change) with CoinGecko onchain
  `/onchain/networks/solana/tokens/{mint}` and `/pools` endpoints for DEX
  liquidity and long-tail tokens. Also supports an optional Demo key
  (`COINGECKO_DEMO_API_KEY` -> `api.coingecko.com`, `x-cg-demo-api-key`),
  degrades transparently to GeckoTerminal public endpoints (labelled in UI)
  when no key is set, and offers a sample mode with labelled fixture data for
  offline demos.
- Solana ground truth via read-only JSON-RPC: `getAccountInfo` (mint/freeze
  authority, decimals), `getTokenSupply`, `getTokenLargestAccounts`
  (top-1/5/10 concentration, with pool/vault caveat shown).
- Transparent rule-based risk score (0–100, Low→Critical). Every point is a
  named red flag with its evidence value; unverifiable items are listed
  explicitly; total data failure yields grade "Unknown", never a fake Low.

## Why CoinGecko is core
Market context (price/liquidity/volume/FDV) is what turns raw on-chain
facts into a risk judgment: thin liquidity + active mint authority +
concentrated supply is a different risk than any one signal alone. The
agent's scoring rules consume CoinGecko fields directly, and degraded mode
still runs on CoinGecko's GeckoTerminal data.

## Tech
Python 3.10+ standard library only (no dependencies), vanilla JS UI,
unit-tested scoring logic, optional Dockerfile. Read-only: no private keys,
no transaction signing.

## Links
- GitHub: [repo URL]
- Demo video (3 min): [video URL]
- Live demo: [optional URL]

## AI disclosure
Built with AI assistance (code, research, and drafting) under human direction.
Scoring rules are fully documented in the README for auditability.

Pre-submission checklist (complete before submitting):
- [ ] Human submitter has reviewed the code and documentation
- [ ] Human submitter has run the full unit test suite and local smoke check
- [ ] Live demo verified with the hackathon Analyst/Pro API key

## Roadmap
Token-2022 extension checks, LP lock/burn verification, holder labelling
(pool/vault exclusion), watchlist + alerting, historical OHLCV and multi-pool
anomaly analytics.
