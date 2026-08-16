"""Ticker/name -> Solana mint resolution via Dexscreener (no API key).

Symbols are NOT unique on Solana (memecoins reuse tickers constantly), so we
disambiguate using everything Fomo hands us:
  - exact symbol match
  - name similarity  (Fomo shows both "Red Tie Skull" and "RTSK")
  - aggregate liquidity + 24h volume  (the real token has real pools; dupes don't)

Returns the best mint plus ranked alternatives, so the fingerprinter can fall
back to the next candidate if the top pick doesn't yield a unique wallet.

Dexscreener search is rate-limited (~300 req/min). Cache if you resolve a lot.
"""
import math
import re
import difflib
import requests

DEXSCREENER_SEARCH = "https://api.dexscreener.com/latest/dex/search"


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def resolve_mint(symbol, name=None, chain="solana", session=None, top=5):
    """Resolve a token symbol (+ optional name) to a Solana mint.

    Returns dict: {query, best, alternatives, ambiguous}.
    `best` is None if nothing matched on the target chain.
    """
    sess = session or requests
    r = sess.get(DEXSCREENER_SEARCH, params={"q": name or symbol}, timeout=20)
    r.raise_for_status()
    pairs = r.json().get("pairs") or []

    want_sym = _norm(symbol)
    want_name = _norm(name) if name else None

    # aggregate all pools per mint on the target chain
    agg = {}
    for p in pairs:
        if (p.get("chainId") or "").lower() != chain:
            continue
        bt = p.get("baseToken") or {}
        mint = bt.get("address")
        if not mint:
            continue
        a = agg.setdefault(mint, {
            "mint": mint, "name": bt.get("name", ""), "symbol": bt.get("symbol", ""),
            "liquidity": 0.0, "volume24": 0.0, "pairs": 0,
        })
        a["liquidity"] += float((p.get("liquidity") or {}).get("usd") or 0)
        a["volume24"] += float((p.get("volume") or {}).get("h24") or 0)
        a["pairs"] += 1

    scored = []
    for a in agg.values():
        sym_ok = _norm(a["symbol"]) == want_sym
        name_sim = (difflib.SequenceMatcher(None, _norm(a["name"]), want_name).ratio()
                    if want_name else 0.0)
        liq_score = min(math.log10(a["liquidity"] + 10) / 7.0, 1.0)  # ~0..1 to ~$10M
        score = 0.45 * (1.0 if sym_ok else 0.0) + 0.35 * name_sim + 0.20 * liq_score
        scored.append({**a,
                       "match_score": round(score, 3),
                       "symbol_match": sym_ok,
                       "name_similarity": round(name_sim, 3)})

    scored.sort(key=lambda x: (x["match_score"], x["liquidity"]), reverse=True)
    best = scored[0] if scored else None
    ambiguous = (len(scored) > 1 and
                 scored[0]["match_score"] - scored[1]["match_score"] < 0.1)
    return {"query": {"symbol": symbol, "name": name},
            "best": best, "alternatives": scored[1:top], "ambiguous": ambiguous}


def enrich_positions(positions, chain="solana", session=None):
    """Attach a resolved `mint` to each position dict in place.

    positions: [{"symbol": "RTSK", "name": "Red Tie Skull", "amount": ...}, ...]
    Adds `mint`, `mint_confidence`, `mint_alternatives` to each.
    """
    for p in positions:
        res = resolve_mint(p.get("symbol", ""), p.get("name"),
                           chain=chain, session=session)
        best = res["best"]
        p["mint"] = best["mint"] if best else None
        p["mint_confidence"] = best["match_score"] if best else 0.0
        p["mint_alternatives"] = [a["mint"] for a in res["alternatives"]]
        p["mint_ambiguous"] = res["ambiguous"]
    return positions
