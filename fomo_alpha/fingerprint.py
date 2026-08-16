"""Resolve a Fomo trader's on-chain wallet by matching their exact position
balances against on-chain holders. Two matching positions is usually enough to
pin a unique wallet, because fractional memecoin balances are near-unique.

Fomo shows tickers, not mints. Map ticker -> mint first (Dexscreener/Birdeye,
or a token list) and attach it to each position, then call resolve_address.
"""
from .helius import Helius


def _norm(raw, decimals):
    try:
        return int(raw) / (10 ** decimals)
    except Exception:
        return 0.0


def resolve_address(positions, helius=None, rel_tol=1e-4):
    """
    positions: [{"mint": <str>, "amount": <float displayed qty>}, ...]
    Needs >= 2 positions WITH mints for a confident match.
    Returns (address | None, debug dict).
    """
    helius = helius or Helius()
    usable = [p for p in positions if p.get("mint") and p.get("amount")]
    if len(usable) < 2:
        return None, {"reason": "need >=2 positions with resolved mints",
                      "usable": len(usable)}

    sets = []
    for p in usable:
        mint, target = p["mint"], float(p["amount"])
        dec = helius.token_decimals(mint)
        tol = max(rel_tol, abs(target) * rel_tol)
        owners = {owner for owner, raw in helius.token_holders(mint)
                  if owner and abs(_norm(raw, dec) - target) <= tol}
        sets.append(owners)

    inter = set.intersection(*sets) if sets else set()
    if len(inter) == 1:
        return next(iter(inter)), {"confidence": "high",
                                   "matched_positions": len(usable)}
    return None, {"reason": "no unique match", "candidates": len(inter),
                  "matched_positions": len(usable)}
