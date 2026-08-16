"""On-chain smart-money discovery.

Pipeline: trending Solana tokens -> top traders of each -> aggregate wallets
that win across MULTIPLE tokens -> ranked watchlist. Those wallets feed
watcher.py (Helius webhooks), whose buy signals feed the executor.

Field names in Birdeye responses can shift, so extraction is defensive and
`probe_shapes()` dumps the real JSON so we map to reality, not guesses.
"""
from collections import defaultdict


# ---- defensive extraction (Birdeye wraps payloads a few different ways) ----
def _items(data):
    """Dig the list of rows out of common Birdeye envelopes."""
    if isinstance(data, list):
        return data
    d = data.get("data", data) if isinstance(data, dict) else {}
    if isinstance(d, list):
        return d
    for k in ("items", "tokens", "traders", "list", "top_traders"):
        v = d.get(k) if isinstance(d, dict) else None
        if isinstance(v, list):
            return v
    return []


def _first(row, *keys, default=None):
    for k in keys:
        if k in row and row[k] not in (None, ""):
            return row[k]
    return default


def _wallet(row):
    return _first(row, "owner", "address", "wallet", "trader", "account")


def _mint(row):
    return _first(row, "address", "mint", "tokenAddress", "token_address")


def _pnl(row):
    # Birdeye uses realizedPnl / totalPnl on top_traders. Prefer realized
    # (profit actually taken) — that's what we'd want to copy.
    v = _first(row, "realizedPnl", "totalPnl", "pnl", "pnlUsd", "pnlUSD",
               "profit", default=0)
    try:
        return float(v)
    except Exception:
        return 0.0


def _volume(row):
    # prefer USD-denominated volume; raw 'volume' is in token units
    v = _first(row, "volumeUsd", "volumeUSD", "volume", "tradeVolume", default=0)
    try:
        return float(v)
    except Exception:
        return 0.0


def _tags(row):
    t = row.get("tags") or []
    return [str(x).lower() for x in t] if isinstance(t, list) else []


def _trade_count(row):
    try:
        return int(_first(row, "trade", "tradeCount", default=0))
    except Exception:
        return 0


# wallets we never want to copy — bots, snipers, MEV, LPs
BOT_TAGS = {"bundler", "sniper", "mev", "bot", "sandwich", "arb", "arbitrage",
            "liquidity", "lp", "market_maker", "mm"}


# ------------------------------- discovery --------------------------------
def discover_smart_money(be, n_tokens=15, traders_per_token=10, time_frame="24h",
                         max_trades=800, skip_bots=True, on_progress=None):
    """Return wallets ranked by cross-token appearances, then realized PnL.

    Filters out bot-tagged wallets and hyperactive accounts. Calls
    on_progress(i, total, symbol, n_traders, n_wallets) after each token so
    callers can show a live heartbeat. Raising inside the loop is caught by the
    caller, which still gets partial `agg` via the returned list.
    """
    trending = _items(be.trending_tokens(limit=n_tokens))
    agg = defaultdict(lambda: {"appearances": 0, "tokens": [], "pnl": 0.0, "vol": 0.0})
    filtered = 0

    def _rank():
        r = [{"wallet": w, "appearances": v["appearances"], "tokens": v["tokens"],
              "total_pnl": round(v["pnl"], 2), "total_volume": round(v["vol"], 2)}
             for w, v in agg.items()]
        r.sort(key=lambda x: (x["appearances"], x["total_pnl"]), reverse=True)
        if r:
            r[0]["filtered_bots"] = filtered
        return r

    for i, tok in enumerate(trending, 1):
        mint = _mint(tok)
        sym = tok.get("symbol", mint[:6] if mint else "?") if isinstance(tok, dict) else "?"
        if not mint:
            continue
        try:
            traders = _items(be.top_traders(mint, limit=traders_per_token,
                                            time_frame=time_frame))
        except KeyboardInterrupt:
            # let the caller stop cleanly, keep what we have
            raise
        except Exception:
            traders = []
        kept = 0
        for tr in traders:
            w = _wallet(tr)
            if not w:
                continue
            if skip_bots and set(_tags(tr)) & BOT_TAGS:
                filtered += 1
                continue
            if _trade_count(tr) > max_trades:
                filtered += 1
                continue
            a = agg[w]
            a["appearances"] += 1
            a["tokens"].append(mint)
            a["pnl"] += _pnl(tr)
            a["vol"] += _volume(tr)
            kept += 1
        if on_progress:
            on_progress(i, len(trending), sym, kept, len(agg))

    return _rank()


def enrich_with_history(ranked, helius, top_n=15, min_days=14, pace=0.3):
    """Inspect the top candidates' on-chain history and tag veterans + profit.

    For each of the top_n wallets, pull its swap history (Helius) and attach
    active_days / distinct_tokens / realized cash-flow PnL. A 'veteran' has a
    real track record (>= min_days active, 5+ tokens); a profitable veteran has
    also pulled out more cash than it put in. Profitable veterans sort first.
    """
    import time
    from .wallet_inspect import inspect_wallet
    from . import jupiter

    sol_price = jupiter.sol_price_usd()   # one call, reused for all wallets
    out = []
    for r in ranked[:top_n]:
        try:
            info = inspect_wallet(r["wallet"], helius, max_tx=100,
                                  sol_price_usd=sol_price)
        except Exception:
            info = {"active_days": 0, "distinct_tokens": 0, "verdict": "NO DATA",
                    "swaps_seen": 0}
        r = dict(r)
        r["active_days"] = info["active_days"]
        r["distinct_tokens"] = info["distinct_tokens"]
        r["history_verdict"] = info["verdict"]
        r["swaps_seen"] = info["swaps_seen"]
        r["net_realized"] = info.get("net_realized")
        r["veteran"] = (info["active_days"] >= min_days and info["distinct_tokens"] >= 5)
        # profitable veteran = track record AND net cash-positive
        r["profitable_veteran"] = bool(r["veteran"] and (info.get("net_realized") or 0) > 0)
        out.append(r)
        time.sleep(pace)   # be gentle on Helius
    # profitable veterans first, then veterans, then by realized PnL, then age
    out.sort(key=lambda x: (x["profitable_veteran"], x["veteran"],
                            x.get("net_realized") or -1e12, x["active_days"]),
             reverse=True)
    return out
    """Print the RAW structure of trending + top_traders so we map fields to
    the real response. Run this once before trusting the aggregation."""
    import json
    print("=" * 60)
    print("TRENDING TOKENS — raw shape")
    print("=" * 60)
    tr = be.trending_tokens(limit=3)
    print(json.dumps(tr, indent=2)[:1200])
    items = _items(tr)
    print(f"\n_items() found {len(items)} rows; first _mint = {_mint(items[0]) if items else None}")

    mint = sample_mint or (_mint(items[0]) if items else None)
    if mint:
        print("\n" + "=" * 60)
        print(f"TOP TRADERS of {mint[:12]}… — raw shape")
        print("=" * 60)
        tt = be.top_traders(mint, limit=3)
        print(json.dumps(tt, indent=2)[:1200])
        rows = _items(tt)
        if rows:
            print(f"\n_items() found {len(rows)} rows")
            print(f"first _wallet = {_wallet(rows[0])}")
            print(f"first _pnl    = {_pnl(rows[0])}")
            print(f"first _volume = {_volume(rows[0])}")
