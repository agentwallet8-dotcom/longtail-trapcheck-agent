"""TrapCheck agent loop: plan -> gather -> reason -> verdict dossier,
plus watch mode with state-change alerts. Every number in a dossier
traces to a named tool call recorded in `trace`."""
import json
import os
import re
from datetime import datetime, timezone

from .clients import CoinGeckoOnchain, SolanaRPC, parse_pool, parse_search_candidates
from .scoring import holder_concentration, pool_age_hours, score_token

MINT_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def is_mint(text):
    return bool(MINT_RE.match((text or "").strip()))


def _now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class TrapCheckAgent:
    def __init__(self, onchain=None, rpc=None, watchlist_path=None):
        self.onchain = onchain or CoinGeckoOnchain()
        self.rpc = rpc or SolanaRPC()
        self.watchlist_path = watchlist_path or os.environ.get(
            "TRAPCHECK_WATCHLIST", "trapcheck-watchlist.json")

    # ---------- plan ----------
    def plan(self, query):
        kind = "mint" if is_mint(query) else "ticker"
        steps = (["resolve ticker via CoinGecko onchain pool search"] if kind == "ticker" else []) + [
            "gather pools (CoinGecko onchain token_pools)",
            "gather mint authorities + supply (Solana RPC getAccountInfo)",
            "gather holder concentration (Solana RPC getTokenLargestAccounts)",
            "reason: rule-based trap scoring with evidence citations",
            "verdict dossier GO/CAUTION/BLOCK",
        ]
        return {"input": query, "input_kind": kind, "steps": steps}

    # ---------- gather + reason ----------
    def check(self, query, now=None):
        plan = self.plan(query)
        trace, mint, resolution = [], None, None
        if plan["input_kind"] == "mint":
            mint = query.strip()
        else:
            raw = self.onchain.search_pools(query.strip())
            trace.append({"tool": "coingecko_onchain:search_pools", "query": query.strip(),
                          "mode": self.onchain.mode})
            candidates = parse_search_candidates(raw)
            exact = [c for c in candidates if c["symbol"].upper() == query.strip().upper() and c["mint"]]
            pool_candidates = exact or [c for c in candidates if c["mint"]]
            if not pool_candidates:
                return self._dossier(query, None, plan, trace, None, [], None,
                                     hard=["ticker not found in CoinGecko onchain pool search"],
                                     resolution={"candidates": candidates})
            # Aggregate by mint: a lone impostor pool can fake a huge reserve
            # (live example: a fake "Bonk" pool showed $1.68M reserve, $0.94
            # volume, vs real BONK's 15 pools). Rank mints by pool count,
            # then summed reserve — breadth of market beats one big number.
            by_mint = {}
            for c in pool_candidates:
                agg = by_mint.setdefault(c["mint"], {"mint": c["mint"], "symbol": c["symbol"],
                                                     "pools": 0, "total_reserve_usd": 0.0})
                agg["pools"] += 1
                agg["total_reserve_usd"] += c["reserve_usd"] or 0
            ranked = sorted(by_mint.values(),
                            key=lambda a: (a["pools"], a["total_reserve_usd"]), reverse=True)
            mint = ranked[0]["mint"]
            resolution = {"chosen_mint": mint, "exact_symbol_matches": len(exact),
                          "candidates_seen": len(candidates),
                          "distinct_mints_for_ticker": ranked,
                          "impersonation_risk": len(ranked) > 1,
                          "note": "mint ranked by exact-symbol pool count then summed reserve; "
                                  "tickers are not unique — always verify the mint"}

        raw_pools = self.onchain.token_pools(mint)
        trace.append({"tool": "coingecko_onchain:token_pools", "mint": mint, "mode": self.onchain.mode})
        pools = [parse_pool(p, mint) for p in (raw_pools or {}).get("data") or []]

        mint_info = self.rpc.mint_info(mint)
        trace.append({"tool": "solana_rpc:getAccountInfo", "mint": mint})
        concentration = None
        if mint_info and not mint_info.get("not_a_mint"):
            try:
                largest = self.rpc.largest_accounts(mint)
                trace.append({"tool": "solana_rpc:getTokenLargestAccounts", "mint": mint,
                              "accounts_returned": len(largest)})
                concentration = holder_concentration(largest, mint_info.get("supply_raw"))
            except Exception as exc:  # public RPC 429s this call; degrade, don't crash
                trace.append({"tool": "solana_rpc:getTokenLargestAccounts", "mint": mint,
                              "error": str(exc)[:200],
                              "note": "holder concentration unavailable this run — "
                                      "set SOLANA_RPC_URL to a dedicated endpoint"})
        return self._dossier(query, mint, plan, trace, mint_info, pools, concentration,
                             resolution=resolution, now=now)

    def _dossier(self, query, mint, plan, trace, mint_info, pools, concentration,
                 hard=None, resolution=None, now=None):
        if hard:
            score, verdict, findings, hard_reasons = 0, "BLOCK", [], hard
        else:
            score, verdict, findings, hard_reasons = score_token(
                mint_info, pools, concentration, now=now)
        best = max(pools, key=lambda p: p.get("reserve_usd") or 0) if pools else None
        return {
            "agent": "TrapCheck Agent", "version": "1.0.0",
            "checked_at": _now(), "query": query, "mint": mint,
            "plan": plan, "trace": trace, "resolution": resolution,
            "verdict": verdict, "score": score,
            "hard_block_reasons": hard_reasons,
            "red_flags": [f for f in findings if f["severity"] in ("critical", "high", "medium")],
            "findings": findings,
            "mint_info": mint_info,
            "holder_concentration": concentration,
            "pools_seen": len(pools),
            "total_reserve_usd": round(sum(p.get("reserve_usd") or 0 for p in pools), 2) if pools else 0,
            "best_pool": ({**best, "age_hours": (round(pool_age_hours(best.get("pool_created_at"), now=now), 2)
                                                 if pool_age_hours(best.get("pool_created_at"), now=now) is not None else None)}
                          if best else None),
            "pools": sorted(pools, key=lambda p: p.get("reserve_usd") or 0, reverse=True)[:10],
            "attribution": "Pool/market data: CoinGecko (GeckoTerminal onchain API). "
                           "Mint/holder data: Solana mainnet JSON-RPC.",
            "disclaimer": "Research aid, not financial advice. Rule-based scoring; "
                          "verify authorities and holder identities before acting.",
        }

    # ---------- watch mode ----------
    def _load_watchlist(self):
        try:
            with open(self.watchlist_path) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {"entries": {}}

    def _save_watchlist(self, data):
        with open(self.watchlist_path, "w") as fh:
            json.dump(data, fh, indent=2)

    @staticmethod
    def snapshot(dossier):
        best = dossier.get("best_pool") or {}
        info = dossier.get("mint_info") or {}
        return {
            "at": dossier["checked_at"], "verdict": dossier["verdict"],
            "score": dossier["score"], "price_usd": best.get("price_usd"),
            "reserve_usd": best.get("reserve_usd"),
            "total_reserve_usd": dossier.get("total_reserve_usd"),
            "volume_h24_usd": best.get("volume_h24_usd"),
            "mint_authority": info.get("mint_authority"),
            "freeze_authority": info.get("freeze_authority"),
        }

    def watchlist_add(self, query):
        dossier = self.check(query)
        if not dossier["mint"]:
            return {"added": False, "reason": "could not resolve to a mint", "dossier": dossier}
        data = self._load_watchlist()
        data["entries"][dossier["mint"]] = {
            "query": query, "added_at": _now(), "last": self.snapshot(dossier)}
        self._save_watchlist(data)
        return {"added": True, "mint": dossier["mint"], "snapshot": data["entries"][dossier["mint"]]["last"],
                "verdict": dossier["verdict"], "score": dossier["score"]}

    def watchlist_list(self):
        data = self._load_watchlist()
        return [{"mint": m, **{k: v.get(k) for k in ("query", "added_at")}, "last": v.get("last")}
                for m, v in sorted(data["entries"].items())]

    def watchlist_remove(self, mint):
        data = self._load_watchlist()
        removed = data["entries"].pop(mint, None) is not None
        if removed:
            self._save_watchlist(data)
        return {"removed": removed, "mint": mint}

    @staticmethod
    def diff_snapshots(old, new, reserve_drop_pct=20.0, volume_spike_x=3.0, price_move_pct=50.0):
        alerts = []
        for field in ("mint_authority", "freeze_authority"):
            if old.get(field) != new.get(field):
                alerts.append({"type": "authority_change", "field": field,
                               "from": old.get(field), "to": new.get(field),
                               "severity": "critical"})
        o_res, n_res = old.get("reserve_usd"), new.get("reserve_usd")
        if o_res and n_res is not None and o_res > 0:
            change = 100.0 * (n_res - o_res) / o_res
            if change <= -abs(reserve_drop_pct):
                alerts.append({"type": "liquidity_drop", "change_pct": round(change, 2),
                               "from_usd": o_res, "to_usd": n_res, "severity": "high"})
        o_vol, n_vol = old.get("volume_h24_usd"), new.get("volume_h24_usd")
        if o_vol and n_vol is not None and o_vol > 0 and n_vol >= volume_spike_x * o_vol:
            alerts.append({"type": "volume_spike", "multiple": round(n_vol / o_vol, 2),
                           "from_usd": o_vol, "to_usd": n_vol, "severity": "medium"})
        o_p, n_p = old.get("price_usd"), new.get("price_usd")
        if o_p and n_p is not None and o_p > 0:
            change = 100.0 * (n_p - o_p) / o_p
            if abs(change) >= price_move_pct:
                alerts.append({"type": "price_move", "change_pct": round(change, 2),
                               "from_usd": o_p, "to_usd": n_p, "severity": "medium"})
        if old.get("verdict") != new.get("verdict"):
            alerts.append({"type": "verdict_change", "from": old.get("verdict"),
                           "to": new.get("verdict"), "severity": "high"})
        return alerts

    def watchlist_scan(self, reserve_drop_pct=20.0, volume_spike_x=3.0):
        data = self._load_watchlist()
        results = []
        for mint, entry in sorted(data["entries"].items()):
            dossier = self.check(mint)
            new = self.snapshot(dossier)
            alerts = self.diff_snapshots(entry.get("last") or {}, new,
                                         reserve_drop_pct=reserve_drop_pct,
                                         volume_spike_x=volume_spike_x)
            entry["last"] = new
            results.append({"mint": mint, "query": entry.get("query"),
                            "verdict": dossier["verdict"], "score": dossier["score"],
                            "alerts": alerts})
        self._save_watchlist(data)
        return {"scanned_at": _now(), "entries": results,
                "alert_count": sum(len(r["alerts"]) for r in results)}
