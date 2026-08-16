"""Inspect a wallet's on-chain swap history — skill signal vs one-off luck.

A wallet can top a single token's leaderboard by luck (or by being the dev /
an insider). The tell is breadth over time: does it trade many tokens with a
sustained pattern, or does it basically exist for the one coin it mooned on?

This pulls the wallet's SWAP history via Helius and summarizes:
  * distinct tokens traded
  * total swaps, buy/sell split
  * active time span (first -> last trade)
  * a plain-language verdict

It deliberately does NOT claim per-trade PnL (that needs price-at-time for every
leg). Breadth + longevity is a robust, cheap skill proxy for a first pass.
"""
import time as _time

# well-known non-signal tokens (stables / SOL) — ignore as "traded tokens"
IGNORE = {
    "So11111111111111111111111111111111111111112",   # WSOL
    "So11111111111111111111111111111111111111111",   # native SOL
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",   # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",   # USDT
}


def inspect_wallet(address, helius, max_tx=100, sol_price_usd=None):
    txns = helius.address_transactions(address, tx_type="SWAP", limit=max_tx) or []
    tokens = {}          # mint -> times seen
    times = []
    buys = sells = 0
    cash_in = cash_out = 0.0   # realized cash flow (USD) via SOL/USDC/USDT legs
    have_price = sol_price_usd is not None
    for t in txns:
        ts = t.get("timestamp") or 0
        if ts:
            times.append(ts)
        # a swap's tokenTransfers carry the mints moved in/out
        for tt in t.get("tokenTransfers", []) or []:
            mint = tt.get("mint")
            if mint and mint not in IGNORE:
                tokens[mint] = tokens.get(mint, 0) + 1
            # cash-flow accounting on the cash legs
            amt = float(tt.get("tokenAmount") or 0)
            if mint in ("EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                        "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"):
                val = amt                                   # stables ~ $1
            elif mint == "So11111111111111111111111111111111111111112" and have_price:
                val = amt * sol_price_usd                   # WSOL priced in USD
            else:
                val = None
            if val is not None:
                if tt.get("fromUserAccount") == address:
                    cash_out += val                         # spent cash (a buy)
                elif tt.get("toUserAccount") == address:
                    cash_in += val                          # received cash (a sell)
        # rough buy/sell read: did the wallet receive a non-cash token (buy)?
        recv = [x for x in (t.get("tokenTransfers") or [])
                if x.get("toUserAccount") == address and x.get("mint") not in IGNORE]
        if recv:
            buys += 1
        else:
            sells += 1

    n_tokens = len(tokens)
    n_swaps = len(txns)
    span_days = 0.0
    if len(times) >= 2:
        span_days = (max(times) - min(times)) / 86400.0

    verdict, note = _verdict(n_tokens, n_swaps, span_days, max_tx)
    result = {
        "wallet": address,
        "swaps_seen": n_swaps,
        "distinct_tokens": n_tokens,
        "buys": buys, "sells": sells,
        "active_days": round(span_days, 1),
        "verdict": verdict,
        "note": note,
        "top_tokens": sorted(tokens.items(), key=lambda x: -x[1])[:5],
    }
    if have_price:
        net = cash_in - cash_out
        result["cash_in"] = round(cash_in, 2)
        result["cash_out"] = round(cash_out, 2)
        result["net_realized"] = round(net, 2)
        result["profitable"] = net > 0
    return result


def _verdict(n_tokens, n_swaps, span_days, max_tx):
    if n_swaps == 0:
        return "NO DATA", "No swap history returned — new, empty, or non-swap wallet."
    if n_tokens <= 1:
        return "LIKELY LUCK / INSIDER", (
            "Trades essentially one token. A leaderboard win here is probably a "
            "single lucky (or insider/dev) position, not a repeatable edge.")
    if n_tokens <= 3 and span_days < 2:
        return "THIN", (
            "Very few tokens over a short window — not enough history to trust. "
            "Watch, don't copy yet.")
    if n_tokens >= 8 and span_days >= 3:
        return "ACTIVE TRADER", (
            "Trades many tokens over a sustained period — a real pattern. Edge is "
            "plausible; worth deeper PnL validation before copying.")
    hint = " (hit the fetch limit — real history may be larger)" if n_swaps >= max_tx else ""
    return "MODERATE", (
        f"Some breadth ({n_tokens} tokens over ~{span_days:.0f}d){hint}. "
        f"Promising but not conclusive — validate further.")
