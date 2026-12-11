# TrapCheck Agent — demo script (≤3:00)

Record terminal + voiceover (or captions). Real commands, real data —
run them live; figures will differ from the README, that's the point.

## 0:00–0:25 — The problem
"TrapCheck is an autonomous due-diligence agent for Solana long-tail
tokens. Before you buy a token you found on X, it checks the traps:
live mint and freeze authorities, thin or fake liquidity, newborn
pools, wash volume, ticker impersonators — and every claim cites the
exact CoinGecko onchain or Solana RPC field it came from."

## 0:25–1:10 — Established token + impersonator catch
Run: `python3 -m trapcheck check BONK`
Point at: GO verdict, authorities revoked, deepest pool reserve/volume
from CoinGecko onchain data — and the TICKER WARNING: two mints share
"BONK", including an impostor whose single pool claimed $1.68M reserve
on under a dollar of volume. TrapCheck ranks by breadth of market and
resolves to the real mint.

## 1:10–1:50 — Fresh long-tail token
Run check on a fresh trending mint (pick one from trending pools that
day): show CAUTION/BLOCK reasoning — pool age in hours, volume many
times the reserve, parabolic 24h move — each finding with its evidence
citation and points.

## 1:50–2:25 — Watch mode + HTML dossier
`python3 -m trapcheck watch add BONK` then `watch scan` — alerts fire
on authority change, liquidity drop >20%, volume spike >3×, verdict
change. Open the HTML dossier (`report` command) briefly.

## 2:25–3:00 — MCP + close
Show `python3 -m trapcheck mcp` answering `tools/list` — other agents
can call `check_token` / `watchlist_scan` as tools. Close: "Stdlib-only
Python, keyless on CoinGecko's GeckoTerminal onchain API with optional
CoinGecko API key, 34 mocked tests, built during the hackathon.
TrapCheck: know if it's a trap before your money does."
