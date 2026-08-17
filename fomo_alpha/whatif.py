"""What-if replay: given a token's real historical price path since some
entry time, simulate the SAME tiered-exit rule spec-trade uses and see what
would have happened. Pure hindsight tool - never trades, never touches a
wallet. Used to compare candidates we didn't pick against the one we did.
"""
from .birdeye import Birdeye


def fetch_price_series(mint, entry_ts, now_ts, be=None):
    be = be or Birdeye()
    data = be._get("/defi/history_price", address=mint, address_type="token",
                    type="1m", time_from=entry_ts - 60, time_to=now_ts)
    items = data.get("data", {}).get("items", [])
    return [(it["unixTime"], it["value"]) for it in items]


def simulate(prices, entry_sol=0.20, tier1_gain=0.5, tier1_frac=0.5,
             trail_dd=0.25, stop_loss=0.35):
    """Replays the exact spec-trade exit rule against a real historical price
    series. Returns outcome + total SOL return, purely hypothetical."""
    if not prices or len(prices) < 2:
        return {"outcome": "insufficient data"}
    entry_price = prices[0][1]
    cost_basis = entry_sol
    realized_sol = 0.0
    tier1_done = False
    peak_val = None
    outcome = "still open"
    tier1_ts = exit_ts = None
    for ts, price in prices[1:]:
        if not tier1_done:
            cur_val = cost_basis * (price / entry_price)
            if cur_val <= cost_basis * (1 - stop_loss):
                realized_sol += cur_val
                cost_basis = 0
                outcome, exit_ts = "hard stop-loss", ts
                break
            if (price / entry_price - 1) >= tier1_gain:
                sold_value = cost_basis * tier1_frac * (price / entry_price)
                realized_sol += sold_value
                cost_basis = cost_basis * (1 - tier1_frac)
                tier1_done, tier1_ts = True, ts
                peak_val = cost_basis * (price / entry_price)
        else:
            cur_val = cost_basis * (price / entry_price)
            if peak_val is None or cur_val > peak_val:
                peak_val = cur_val
            hard_stop = cur_val <= cost_basis * (1 - stop_loss)
            trail_stop = peak_val and cur_val <= peak_val * (1 - trail_dd)
            if hard_stop or trail_stop:
                realized_sol += cur_val
                cost_basis = 0
                outcome = "hard stop-loss" if hard_stop else "trailing stop"
                exit_ts = ts
                break
    final_price = prices[-1][1]
    open_val = cost_basis * (final_price / entry_price) if cost_basis > 0 else 0
    total_value = realized_sol + open_val
    return {
        "outcome": outcome,
        "tier1_hit": tier1_done,
        "tier1_ts": tier1_ts,
        "exit_ts": exit_ts,
        "realized_sol": round(realized_sol, 6),
        "open_value_sol": round(open_val, 6),
        "total_value_sol": round(total_value, 6),
        "total_return_pct": round((total_value / entry_sol - 1) * 100, 2),
        "price_change_pct": round((final_price / entry_price - 1) * 100, 2),
        "minutes_elapsed": round((prices[-1][0] - prices[0][0]) / 60, 1),
    }


def run_whatif(candidates, entry_ts, now_ts, entry_sol=0.20, **rule_kwargs):
    """candidates: {symbol: mint}. Returns {symbol: simulate() result}."""
    be = Birdeye()
    out = {}
    for sym, mint in candidates.items():
        prices = fetch_price_series(mint, entry_ts, now_ts, be=be)
        out[sym] = simulate(prices, entry_sol=entry_sol, **rule_kwargs)
    return out
