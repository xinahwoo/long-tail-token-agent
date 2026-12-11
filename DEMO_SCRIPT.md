# 3-Minute Demo Script — Solana Token Due-Diligence Agent

Setup before recording: `COINGECKO_PRO_API_KEY=... python3 app.py` (or
`COINGECKO_DEMO_API_KEY=... python3 app.py` for a Demo key), open
http://127.0.0.1:8765. Have the USDC mint ready to paste. If no key yet,
record in degraded mode and say so on camera (honesty is part of the pitch).

**0:00–0:30 — Problem**
"Every day new Solana tokens launch, and the first question is not 'will it
moon' but 'can the issuer freeze my account, inflate supply, or dump half
the float?' Checking that means five tabs: explorer, DEX screener,
CoinGecko, holder list, pool page. This agent does it in one paste."

**0:30–1:15 — Live runs on known tokens (BONK, then USDC)**
Click the BONK example: authorities renounced, deep liquidity, Low grade.
Then USDC: price/liquidity look perfect, yet grade is High because Circle
retains mint + freeze authority — "the agent reports the fact and the
evidence; interpreting issuer trust is your call, it never says buy or
sell." Point at source + timestamp on every card. "Nothing is a black box."

**1:15–2:00 — A risky profile (Sample report button)**
"This sample fixture shows what a dangerous token looks like: active mint
authority, 42% in one account, $38k liquidity, FDV 8× market cap. Each red
flag lists the exact evidence value and how many points it added. The
scoring table is in the README — judges can audit every rule."

**2:00–2:40 — Honesty features**
Show the degraded-mode banner / "Could not verify" card. "If the API key is
missing or a token isn't listed, the agent says what it could not verify
instead of inventing numbers. If both sources fail, the grade is Unknown,
not a fake Low. And it never gives buy or sell advice."

**2:40–3:00 — Close**
"Read-only, no keys, no signing, stdlib Python, unit-tested scoring.
CoinGecko is the market-data core; Solana RPC is the ground truth for
authority and concentration. Roadmap: Token-2022 extension checks, LP lock
verification, watchlist alerts."
