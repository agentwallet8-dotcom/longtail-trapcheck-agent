# TrapCheck Agent

**Autonomous token due-diligence agent for Solana long-tail tokens.**
Give it a mint address or a ticker; it plans its checks, gathers evidence
from CoinGecko onchain data and Solana RPC, reasons over trap patterns
with a rule-based scorer where **every claim cites the exact tool call,
field and value it came from**, and returns a **GO / CAUTION / BLOCK**
dossier. It can also watch tokens over time and alert on state changes,
and other agents can call it over **MCP**.

Built during the Long Tail Hackathon (Superteam × CoinGecko), AI Agents
track, December 2026. Python 3.10+ standard library only — zero installs.

## Screenshots (live runs, 15 Dec 2026)

BONK dossier — GO 80/100, with a ticker-impersonation warning (a second
mint shares the BONK ticker) and every finding citing its tool call:

![TrapCheck BONK dossier](screenshots/trapcheck-bonk-dossier.svg)

USDC dossier — CAUTION 50/100: regulated stablecoins legitimately keep
live mint/freeze authorities, and the scorer flags them mechanically:

![TrapCheck USDC caution dossier](screenshots/trapcheck-usdc-caution.svg)

Watchlist scan — re-checks watched tokens and reports state-change alerts:

![TrapCheck watchlist scan](screenshots/trapcheck-watch-scan.svg)

## Why

Long-tail Solana tokens are where retail gets trapped: live mint/freeze
authorities, one thin pool dressed up as a big market, newborn pools,
wash-traded volume, parabolic charts, and ticker impersonators. Checking
all of that by hand takes minutes per token and is easy to skip under
FOMO. TrapCheck does it in seconds, shows its evidence, and keeps
watching after you've bought (or decided not to).

It caught a real one during development (11 Dec 2026): searching `BONK`
surfaced an impostor mint (`BonkUg9t…`) whose single pool claimed a
**$1.68M reserve on $0.94 of 24h volume** — bigger on paper than real
BONK's deepest pool. TrapCheck now ranks ticker matches by breadth of
market (pool count, then summed reserve), resolves to the real BONK
mint, and prints a ticker-impersonation warning listing both mints.

## How the agent works

```
plan ──► gather ──► reason ──► verdict dossier ──► watch (re-check + alert)
```

1. **Plan** — mint vs ticker input; ticker resolution step if needed.
2. **Gather** (each call recorded in the dossier `trace`):
   - CoinGecko onchain: pool search (ticker), token pools — reserve,
     24h/1h volume, price, FDV, pool age, price change, buy/sell counts.
   - Solana RPC `getAccountInfo` — mint authority, freeze authority,
     decimals, supply.
   - Solana RPC `getTokenLargestAccounts` — top-1 / top-10 holder
     concentration as % of supply.
3. **Reason** — deterministic rule scorer (no LLM hallucination surface):
   live authorities, concentration, reserve depth, pool age,
   volume/reserve churn, FDV-vs-reserve thin backing, price collapse /
   parabolic, sell pressure, missing market. Each finding carries
   `{source, field, value}` evidence.
4. **Verdict** — score 0–100 → GO (≥75) / CAUTION (≥45) / BLOCK,
   with hard-block reasons (no mint, no pools, unknown ticker).
5. **Watch** — snapshot watchlist entries; re-scan alerts on authority
   change, liquidity drop >20% (configurable), volume spike >3×,
   price move >50%, or verdict change.

## How the CoinGecko API is used

Pool/market data comes from **CoinGecko's onchain data** (GeckoTerminal
API, CoinGecko's onchain product):

- `GET /search/pools?query=<ticker>&network=solana` — ticker resolution
- `GET /networks/solana/tokens/<mint>/pools` — all pools for a mint:
  `reserve_in_usd`, `volume_usd`, price, `fdv_usd`, `pool_created_at`,
  `price_change_percentage`, `transactions` (buys/sells)
- `GET /networks/solana/trending_pools` — fresh-pool discovery

It runs **keyless** against the public GeckoTerminal endpoints. If you
have a CoinGecko API key, set it and the same onchain endpoints are
called through the CoinGecko API instead:

```bash
export COINGECKO_API_KEY=...        # optional
export COINGECKO_PLAN=demo          # demo (default) or pro
# demo -> https://api.coingecko.com/api/v3/onchain        (x-cg-demo-api-key)
# pro  -> https://pro-api.coingecko.com/api/v3/onchain    (x-cg-pro-api-key)
```

**Attribution:** Market/pool data provided by
[CoinGecko](https://www.coingecko.com) via the GeckoTerminal onchain
API. Mint/holder data from Solana mainnet JSON-RPC.

## Quick start

```bash
git clone <repo> && cd longtail-trapcheck-agent
cp .env.example .env   # optional; everything works keyless

python3 -m trapcheck check BONK
python3 -m trapcheck check DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263 --json
python3 -m trapcheck report BONK -o bonk.html        # HTML dossier
python3 -m trapcheck watch add BONK
python3 -m trapcheck watch scan                      # alerts on state change
python3 -m trapcheck watch scan --interval 300 --iterations 12
python3 -m trapcheck mcp                             # MCP server on stdio
python3 -m unittest discover -s tests -v             # 34 mocked tests
```

Example output (live, 11 Dec 2026):

```
=== TrapCheck Agent dossier ===
Query: BONK  Mint: DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263
VERDICT: GO  (trap-safety score 80/100)
  TICKER WARNING: 2 distinct mints share this ticker: DezXAZ8z… (15 pools), BonkUg9t… (1 pools)
Deepest pool: Bonk / USDC on meteora
  price $1.85e-06 | reserve $188,802 | 24h vol $145,940 | age 5381.73h | 24h -3.04%
Mint authority: revoked | Freeze authority: revoked
Findings (each cites its tool-call evidence):
  [medium] FDV is 864x the deepest reserve … <- coingecko_onchain:token_pools fdv_usd/reserve_in_usd=863.9
```

## MCP — callable by other agents

`python3 -m trapcheck mcp` speaks MCP (JSON-RPC 2.0 over stdio,
protocol 2024-11-05) with tools:

| Tool | Purpose |
|---|---|
| `check_token` | Full GO/CAUTION/BLOCK dossier for a mint or ticker |
| `watchlist_add` | Add + snapshot a token |
| `watchlist_scan` | Re-check watchlist, return state-change alerts |
| `watchlist_list` | Entries with last snapshots |

Any MCP client (Claude, Cursor, another agent) can register it as a
stdio server and get due diligence as a tool call.

## Differentiation from Exit Radar

The same team also entered the Trading track with **Exit Radar**, a
*different project*: it scores **wallet positions you already hold**
for exit risk. TrapCheck is a **research/monitoring agent for tokens
you don't hold yet** — pre-entry due diligence, ticker-impersonation
detection, watchlist state-change alerts, and an MCP interface for
other agents. Different input (token vs wallet), different question
("is this a trap?" vs "when do I exit?"), different codebase, no shared
scoring logic. Per hackathon rules — one project per track, different
projects per track — each stands on its own.

## Limitations (honest list)

- **Rule-based, not predictive.** It flags structural trap patterns; a
  GO verdict is not a buy signal and says nothing about price direction.
- **Holder concentration** uses largest token accounts, which include
  pool vaults/CEX wallets — high concentration is a "verify who this
  is" flag, not proof of a dev wallet. The public Solana RPC also
  rate-limits `getTokenLargestAccounts` (HTTP 429); TrapCheck degrades
  to an explicit "not verified" finding (−5) instead of guessing. Set
  `SOLANA_RPC_URL` to a dedicated endpoint for reliable holder data.
- **Authorities are mechanical.** Regulated stablecoins (e.g. USDC)
  legitimately keep mint/freeze authorities and score CAUTION; context
  matters.
- **Reserve figures** are as reported by the onchain API; concentrated-
  liquidity pools can report very large reserves. Volume and age are
  cross-checked precisely because a single reserve number can lie
  (see the fake-BONK example above).
- **Ticker resolution is heuristic** (pool breadth). The dossier always
  lists every distinct mint sharing the ticker — verify before acting.
- Solana only; first page of pools (20) per token.

## Project layout

```
trapcheck/
  clients.py    CoinGecko onchain + Solana RPC clients (injectable transport)
  scoring.py    rule-based trap scorer, evidence-cited findings
  agent.py      plan/gather/reason loop, watchlist + state-change diffing
  render.py     text + self-contained HTML dossier
  mcp_server.py MCP stdio server (check_token / watchlist_*)
  cli.py        check / report / watch / mcp commands
tests/          34 unittest cases, mocked network
examples/       live HTML dossiers captured 11 Dec 2026
demo/           ≤3-minute demo script
```

## License

MIT. Research aid, not financial advice.
