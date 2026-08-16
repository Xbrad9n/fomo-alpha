"""Honeypot / rug filter for Solana SPL & Token-2022 tokens.

Runs before any auto-buy. Each check returns one of: "ok" | "warn" | "fail".
A single hard "fail" -> verdict BLOCK. Any "warn" -> RISKY. All ok -> OK.

Checks:
  authorities   -- freeze authority present = FAIL (they can lock your sells);
                   mint authority present = WARN (they can inflate + dump)
  transfer_fee  -- Token-2022 transfer-fee extension = WARN/FAIL by size (tax)
  concentration -- top holders' share of supply (LP/burn caveat below)
  sellable      -- live Jupiter sell quote; no route = FAIL (classic honeypot);
                   high price impact = WARN (too thin to exit)

NOT foolproof: delayed rugs, LP-unlock timers, and fresh-mint tricks can pass a
snapshot. Treat OK as "no obvious trap now," not "safe forever."
"""
from . import jupiter

TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"

DEFAULTS = {
    "sell_test_tokens": 10_000,   # notional token amount for the sell-quote probe
    "max_price_impact": 0.15,     # >15% impact on the probe = warn
    "top10_warn": 0.60,           # top-10 holders > 60% of supply = warn
    "top10_fail": 0.85,           # > 85% = fail
    "transfer_fee_warn_bps": 300, # >3% tax = warn
    "transfer_fee_fail_bps": 1000,# >10% tax = fail
}


def _authorities(info):
    parsed = ((info or {}).get("data") or {}).get("parsed") or {}
    d = parsed.get("info") or {}
    freeze = d.get("freezeAuthority")
    mint = d.get("mintAuthority")
    checks = []
    if freeze:
        checks.append(("authorities", "fail", "freeze authority active — they can freeze your account and block sells"))
    else:
        checks.append(("authorities", "ok", "freeze authority renounced"))
    if mint:
        checks.append(("mint_authority", "warn", "mint authority active — supply can be inflated"))
    else:
        checks.append(("mint_authority", "ok", "mint authority renounced"))
    return checks, d


def _transfer_fee(info, cfg):
    parsed = ((info or {}).get("data") or {}).get("parsed") or {}
    for ext in (parsed.get("info") or {}).get("extensions", []) or []:
        if ext.get("extension") == "transferFeeConfig":
            state = ext.get("state") or {}
            newer = state.get("newerTransferFee") or {}
            bps = int(newer.get("transferFeeBasisPoints", 0) or 0)
            if bps >= cfg["transfer_fee_fail_bps"]:
                return ("transfer_fee", "fail", f"transfer tax {bps/100:.1f}%")
            if bps >= cfg["transfer_fee_warn_bps"]:
                return ("transfer_fee", "warn", f"transfer tax {bps/100:.1f}%")
            return ("transfer_fee", "ok", f"transfer tax {bps/100:.1f}%")
    return ("transfer_fee", "ok", "no transfer fee")


def _concentration(largest, supply_ui, cfg):
    if not largest or not supply_ui:
        return ("concentration", "warn", "could not read holders/supply")
    top10 = sorted((a.get("uiAmount") or 0 for a in largest), reverse=True)[:10]
    share = sum(top10) / supply_ui if supply_ui else 1.0
    msg = f"top-10 hold {share*100:.0f}% (note: LP pool inflates this)"
    if share >= cfg["top10_fail"]:
        return ("concentration", "fail", msg)
    if share >= cfg["top10_warn"]:
        return ("concentration", "warn", msg)
    return ("concentration", "ok", msg)


def screen(mint, helius, cfg=None, jup_session=None):
    """Run all checks. Returns {mint, verdict, checks:[{name,status,detail}]}."""
    cfg = {**DEFAULTS, **(cfg or {})}
    checks = []

    info = helius.account_info(mint)
    auth_checks, mint_info = _authorities(info)
    checks.extend(auth_checks)
    checks.append(_transfer_fee(info, cfg))

    decimals = int(mint_info.get("decimals", 0) or 0)
    try:
        supply_ui = int(mint_info.get("supply", 0)) / (10 ** decimals) if decimals else 0
    except Exception:
        supply_ui = 0
    checks.append(_concentration(helius.largest_accounts(mint), supply_ui, cfg))

    # sellability probe
    amount_raw = cfg["sell_test_tokens"] * (10 ** decimals) if decimals else cfg["sell_test_tokens"]
    sellable, impact, _ = jupiter.can_sell(mint, amount_raw, session=jup_session)
    if not sellable:
        checks.append(("sellable", "fail", "no Jupiter sell route — likely honeypot"))
    elif impact is not None and impact > cfg["max_price_impact"]:
        checks.append(("sellable", "warn", f"sell price impact {impact*100:.0f}% — very thin"))
    else:
        checks.append(("sellable", "ok", "sell route exists"))

    checks = [{"name": n, "status": s, "detail": d} for (n, s, d) in checks]
    statuses = {c["status"] for c in checks}
    verdict = "BLOCK" if "fail" in statuses else ("RISKY" if "warn" in statuses else "OK")
    return {"mint": mint, "verdict": verdict, "checks": checks}
