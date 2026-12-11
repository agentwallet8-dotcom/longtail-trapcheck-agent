"""Text + self-contained HTML dossier rendering."""
import html


def _money(v):
    if v is None:
        return "n/a"
    if abs(v) >= 1_000_000:
        return f"${v/1_000_000:,.2f}M"
    if abs(v) >= 1_000:
        return f"${v:,.0f}"
    if abs(v) < 0.01 and v != 0:
        return f"${v:.3g}"
    return f"${v:,.4f}" if abs(v) < 1 else f"${v:,.2f}"


def render_text(d):
    lines = [
        f"=== TrapCheck Agent dossier ===",
        f"Query: {d['query']}  Mint: {d['mint'] or 'unresolved'}  Checked: {d['checked_at']}",
        f"VERDICT: {d['verdict']}  (trap-safety score {d['score']}/100)",
    ]
    res = d.get("resolution") or {}
    if res.get("impersonation_risk"):
        mints = ", ".join(f"{m['mint']} ({m['pools']} pools)" for m in res["distinct_mints_for_ticker"])
        lines.append(f"  TICKER WARNING: {len(res['distinct_mints_for_ticker'])} distinct mints "
                     f"share this ticker: {mints}")
    for r in d["hard_block_reasons"]:
        lines.append(f"  HARD BLOCK: {r}")
    best = d.get("best_pool")
    if best:
        lines += [
            f"Deepest pool: {best['name']} on {best['dex']} ({best['address']})",
            f"  price {_money(best['price_usd'])} | reserve {_money(best['reserve_usd'])} | "
            f"24h vol {_money(best['volume_h24_usd'])} | age {best.get('age_hours')}h | "
            f"24h {best['price_change_h24_pct']}%",
            f"Pools seen: {d['pools_seen']} | total reserve {_money(d['total_reserve_usd'])}",
        ]
    info = d.get("mint_info") or {}
    if info and not info.get("not_a_mint"):
        lines.append(f"Mint authority: {info.get('mint_authority') or 'revoked'} | "
                     f"Freeze authority: {info.get('freeze_authority') or 'revoked'} | "
                     f"decimals {info.get('decimals')}")
    conc = d.get("holder_concentration")
    if conc:
        lines.append(f"Holders: top1 {conc['top1_pct']:.2f}% | top10 {conc['top10_pct']:.2f}% "
                     f"of supply (largest accounts; may include pool vaults)")
    lines.append("Findings (each cites its tool-call evidence):")
    for f in d["findings"]:
        ev = f["evidence"]
        lines.append(f"  [{f['severity']}] {f['claim']} ({f['points']:+d}) "
                     f"<- {ev['source']} {ev['field']}={ev['value']}")
    lines.append("Trace: " + " -> ".join(t["tool"] for t in d["trace"]))
    lines.append(d["attribution"])
    lines.append(d["disclaimer"])
    return "\n".join(lines)


_VERDICT_COLOR = {"GO": "#1a7f37", "CAUTION": "#b25e09", "BLOCK": "#b42318"}


def render_html(d):
    e = html.escape
    best = d.get("best_pool") or {}
    rows = "".join(
        f"<tr><td>{e(f['severity'])}</td><td>{e(f['claim'])}</td><td>{f['points']:+d}</td>"
        f"<td><code>{e(f['evidence']['source'])} {e(str(f['evidence']['field']))}="
        f"{e(str(f['evidence']['value']))}</code></td></tr>"
        for f in d["findings"])
    pools = "".join(
        f"<tr><td>{e(str(p['name']))}</td><td>{e(str(p['dex']))}</td>"
        f"<td>{_money(p['reserve_usd'])}</td><td>{_money(p['volume_h24_usd'])}</td>"
        f"<td>{e(str(p['pool_created_at']))}</td></tr>" for p in d["pools"])
    hard = "".join(f"<li>HARD BLOCK: {e(r)}</li>" for r in d["hard_block_reasons"])
    color = _VERDICT_COLOR.get(d["verdict"], "#333")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>TrapCheck dossier — {e(str(d['query']))}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#1c1c1c}}
.verdict{{background:{color};color:#fff;padding:1rem;border-radius:8px;font-size:1.4rem;font-weight:700}}
table{{border-collapse:collapse;width:100%;margin:1rem 0}}td,th{{border:1px solid #ddd;padding:.4rem;text-align:left}}
code{{font-size:.82em;word-break:break-all}}footer{{color:#555;font-size:.9em}}</style></head>
<body><h1>TrapCheck Agent dossier</h1>
<p>Query: <b>{e(str(d['query']))}</b> · Mint: <code>{e(str(d['mint']))}</code> · Checked {e(d['checked_at'])}</p>
<div class="verdict">{e(d['verdict'])} — trap-safety score {d['score']}/100</div>
<ul>{hard}</ul>
<h2>Deepest pool</h2>
<p>{e(str(best.get('name')))} on {e(str(best.get('dex')))} · price {_money(best.get('price_usd'))} ·
reserve {_money(best.get('reserve_usd'))} · 24h volume {_money(best.get('volume_h24_usd'))} ·
age {best.get('age_hours')}h · pools seen {d['pools_seen']} · total reserve {_money(d['total_reserve_usd'])}</p>
<h2>Findings — every claim cites its tool call</h2>
<table><tr><th>Severity</th><th>Claim</th><th>Points</th><th>Evidence</th></tr>{rows}</table>
<h2>Pools (by reserve)</h2>
<table><tr><th>Pool</th><th>DEX</th><th>Reserve</th><th>24h volume</th><th>Created</th></tr>{pools}</table>
<footer><p>{e(d['attribution'])}</p><p>{e(d['disclaimer'])}</p></footer>
</body></html>"""
