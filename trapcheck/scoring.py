"""Rule-based trap scoring. Every finding cites the tool-call evidence
(source + field + value) it came from — no number without a trace."""
from datetime import datetime, timezone


def _finding(fid, severity, points, claim, source, field, value):
    return {"id": fid, "severity": severity, "points": points, "claim": claim,
            "evidence": {"source": source, "field": field, "value": value}}


def pool_age_hours(created_at, now=None):
    if not created_at:
        return None
    try:
        t = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    now = now or datetime.now(timezone.utc)
    return max(0.0, (now - t).total_seconds() / 3600.0)


def holder_concentration(largest, supply_raw):
    """Top-1 / top-10 share of supply from getTokenLargestAccounts."""
    try:
        supply = float(supply_raw)
    except (TypeError, ValueError):
        return None
    if supply <= 0 or not largest:
        return None
    amounts = sorted((float(x.get("amount") or 0) for x in largest), reverse=True)
    return {
        "accounts_seen": len(amounts),
        "top1_pct": round(100.0 * amounts[0] / supply, 4),
        "top10_pct": round(100.0 * sum(amounts[:10]) / supply, 4),
        "top1_account": (largest[0] or {}).get("address"),
    }


def score_token(mint_info, pools, concentration, now=None):
    """Return (score 0-100, verdict, findings, hard_block_reasons)."""
    findings, hard = [], []
    score = 100

    def deduct(fid, sev, pts, claim, source, field, value):
        nonlocal score
        score -= pts
        findings.append(_finding(fid, sev, -pts, claim, source, field, value))

    # --- mint account (Solana RPC getAccountInfo) ---
    if mint_info is None:
        hard.append("mint account not found on Solana mainnet")
        deduct("mint_missing", "critical", 60, "Mint account not found — not a live SPL mint",
               "solana_rpc:getAccountInfo", "value", None)
    elif mint_info.get("not_a_mint"):
        hard.append("account exists but is not an SPL mint")
        deduct("not_a_mint", "critical", 60, "Account is not an SPL mint",
               "solana_rpc:getAccountInfo", "data.parsed.type", "not mint")
    else:
        if mint_info.get("mint_authority"):
            deduct("mint_authority_live", "high", 25,
                   "Mint authority is live — supply can be inflated at any time",
                   "solana_rpc:getAccountInfo", "mintAuthority", mint_info["mint_authority"])
        else:
            findings.append(_finding("mint_authority_revoked", "info", 0,
                "Mint authority revoked — supply cannot be inflated",
                "solana_rpc:getAccountInfo", "mintAuthority", None))
        if mint_info.get("freeze_authority"):
            deduct("freeze_authority_live", "high", 20,
                   "Freeze authority is live — holder accounts can be frozen",
                   "solana_rpc:getAccountInfo", "freezeAuthority", mint_info["freeze_authority"])
        else:
            findings.append(_finding("freeze_authority_revoked", "info", 0,
                "Freeze authority revoked — accounts cannot be frozen",
                "solana_rpc:getAccountInfo", "freezeAuthority", None))

    # --- holder concentration (Solana RPC getTokenLargestAccounts) ---
    if concentration is None and mint_info and not mint_info.get("not_a_mint"):
        deduct("holder_concentration_unknown", "low", 5,
               "Holder concentration could not be verified this run (RPC limit) — treat as unknown, not clean",
               "solana_rpc:getTokenLargestAccounts", "value", None)
    if concentration:
        t1, t10 = concentration["top1_pct"], concentration["top10_pct"]
        if t1 > 50:
            deduct("top_holder_majority", "critical", 25,
                   f"Largest account holds {t1:.1f}% of supply (may include pool vaults — verify)",
                   "solana_rpc:getTokenLargestAccounts", "top1_pct", t1)
        elif t1 > 30:
            deduct("top_holder_high", "high", 15,
                   f"Largest account holds {t1:.1f}% of supply (may include pool vaults — verify)",
                   "solana_rpc:getTokenLargestAccounts", "top1_pct", t1)
        elif t1 > 20:
            deduct("top_holder_elevated", "medium", 8,
                   f"Largest account holds {t1:.1f}% of supply (may include pool vaults — verify)",
                   "solana_rpc:getTokenLargestAccounts", "top1_pct", t1)
        if t10 > 80:
            deduct("top10_concentrated", "high", 15,
                   f"Top 10 accounts hold {t10:.1f}% of supply",
                   "solana_rpc:getTokenLargestAccounts", "top10_pct", t10)
        elif t10 > 60:
            deduct("top10_elevated", "medium", 8,
                   f"Top 10 accounts hold {t10:.1f}% of supply",
                   "solana_rpc:getTokenLargestAccounts", "top10_pct", t10)

    # --- pools (CoinGecko onchain / GeckoTerminal) ---
    if not pools:
        hard.append("no DEX pools found on CoinGecko onchain data")
        deduct("no_pools", "critical", 40, "No DEX pools found — no market to exit into",
               "coingecko_onchain:token_pools", "data", [])
        return max(0, score), "BLOCK", findings, hard

    best = max(pools, key=lambda p: p.get("reserve_usd") or 0)
    total_reserve = sum(p.get("reserve_usd") or 0 for p in pools)
    reserve = best.get("reserve_usd") or 0
    src = "coingecko_onchain:token_pools"
    if reserve < 1000:
        deduct("reserve_dust", "critical", 30,
               f"Deepest pool reserve is ${reserve:,.0f} — exit would crush the price",
               src, "reserve_in_usd", reserve)
    elif reserve < 10000:
        deduct("reserve_thin", "high", 20, f"Deepest pool reserve is only ${reserve:,.0f}",
               src, "reserve_in_usd", reserve)
    elif reserve < 50000:
        deduct("reserve_shallow", "medium", 10, f"Deepest pool reserve is ${reserve:,.0f}",
               src, "reserve_in_usd", reserve)
    elif reserve < 250000:
        deduct("reserve_modest", "low", 5, f"Deepest pool reserve is ${reserve:,.0f}",
               src, "reserve_in_usd", reserve)

    age_h = pool_age_hours(best.get("pool_created_at"), now=now)
    if age_h is not None:
        if age_h < 1:
            deduct("pool_newborn", "high", 20, f"Deepest pool is {age_h:.1f}h old",
                   src, "pool_created_at", best["pool_created_at"])
        elif age_h < 24:
            deduct("pool_fresh", "medium", 12, f"Deepest pool is {age_h:.1f}h old",
                   src, "pool_created_at", best["pool_created_at"])
        elif age_h < 24 * 7:
            deduct("pool_young", "low", 5, f"Deepest pool is {age_h/24:.1f} days old",
                   src, "pool_created_at", best["pool_created_at"])

    vol = best.get("volume_h24_usd")
    if vol is not None:
        if vol < 100:
            deduct("volume_dead", "high", 10, f"24h volume is ${vol:,.0f} — effectively no market",
                   src, "volume_usd.h24", vol)
        elif vol < 1000:
            deduct("volume_low", "medium", 5, f"24h volume is only ${vol:,.0f}",
                   src, "volume_usd.h24", vol)
        if reserve > 0 and vol / reserve > 10:
            deduct("volume_churn", "medium", 10,
                   f"24h volume is {vol/reserve:.1f}x the reserve — churn/wash-trading pattern",
                   src, "volume_usd.h24/reserve_in_usd", round(vol / reserve, 2))

    fdv = best.get("fdv_usd")
    if fdv and reserve > 0 and fdv / reserve > 100:
        deduct("fdv_thin_backing", "medium", 10,
               f"FDV is {fdv/reserve:.0f}x the deepest reserve — valuation rests on thin liquidity",
               src, "fdv_usd/reserve_in_usd", round(fdv / reserve, 1))

    pc = best.get("price_change_h24_pct")
    if pc is not None:
        if pc < -80:
            deduct("price_collapse", "high", 15, f"Price is {pc:.1f}% in 24h — collapsing",
                   src, "price_change_percentage.h24", pc)
        elif pc < -50:
            deduct("price_dump", "medium", 8, f"Price is {pc:.1f}% in 24h",
                   src, "price_change_percentage.h24", pc)
        elif pc > 300:
            deduct("price_parabolic", "medium", 8, f"Price is +{pc:.0f}% in 24h — parabolic, late-entry trap risk",
                   src, "price_change_percentage.h24", pc)

    buys, sells = best.get("buys_h24"), best.get("sells_h24")
    if buys and sells and (buys + sells) > 20 and sells > 2 * buys:
        deduct("sell_pressure", "medium", 8,
               f"Sells outnumber buys {sells}:{buys} in 24h",
               src, "transactions.h24", {"buys": buys, "sells": sells})

    score = max(0, min(100, score))
    if hard:
        verdict = "BLOCK"
    elif score >= 75:
        verdict = "GO"
    elif score >= 45:
        verdict = "CAUTION"
    else:
        verdict = "BLOCK"
    return score, verdict, findings, hard
