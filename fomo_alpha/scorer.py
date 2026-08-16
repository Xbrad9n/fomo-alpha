"""Composite wallet scoring. Pure math, no I/O.

Weights every signal you asked for:
  pnl              -- window return + win rate
  consistency      -- low drawdown + positive risk-adjusted returns
  early_entry      -- filled by the on-chain layer (0 until then)
  hold_discipline  -- not too scalpy, not bag-holding
  activity         -- enough sample, penalize churn
"""
import math
from .config import WEIGHTS
from .models import Trader


def _clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def max_drawdown(curve):
    if not curve or len(curve) < 2:
        return 0.0
    peak, mdd = curve[0], 0.0
    for v in curve:
        peak = max(peak, v)
        if peak > 0:
            mdd = max(mdd, (peak - v) / peak)
    return mdd


def window_return(curve):
    if not curve or len(curve) < 2 or curve[0] <= 0:
        return 0.0
    return (curve[-1] - curve[0]) / curve[0]


def sharpe_like(curve):
    """Mean/std of step returns — a consistency proxy."""
    if not curve or len(curve) < 3:
        return 0.0
    rets = [(b - a) / a for a, b in zip(curve, curve[1:]) if a > 0]
    if len(rets) < 2:
        return 0.0
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    sd = math.sqrt(var)
    return m / sd if sd > 1e-9 else 0.0


def pnl_score(t: Trader):
    r = window_return(t.equity_curve)
    base = 0.5 + 0.5 * math.tanh(r * 2)          # 0%->.5, +50%->~.9, -50%->~.1
    if t.win_rate is not None:
        base = 0.6 * base + 0.4 * _clamp(t.win_rate)
    return _clamp(base)


def consistency_score(t: Trader):
    dd = 1.0 - _clamp(max_drawdown(t.equity_curve))       # low drawdown = good
    sh = 0.5 + 0.5 * math.tanh(sharpe_like(t.equity_curve))
    return _clamp(0.5 * dd + 0.5 * sh)


def hold_discipline_score(t: Trader):
    """Log-bell centered near ~8h. Punishes scalping and bag-holding alike."""
    h = t.avg_hold_hours
    if h is None:
        return 0.5
    if h <= 0:
        return 0.0
    x = math.log(h) - math.log(8)
    return _clamp(math.exp(-(x * x) / 2.0))


def activity_score(t: Trader):
    n = t.trade_count
    if n <= 0:
        return 0.0
    sample = _clamp(n / 50.0)                 # ~50 trades = solid sample
    churn = _clamp((n - 1500) / 3000.0)       # very high counts = fee-bleed churn
    return _clamp(sample - 0.5 * churn)


def early_entry_score(t: Trader):
    return t.early_entry_score if t.early_entry_score is not None else 0.0


def score(t: Trader):
    comps = {
        "pnl":             pnl_score(t),
        "consistency":     consistency_score(t),
        "early_entry":     early_entry_score(t),
        "hold_discipline": hold_discipline_score(t),
        "activity":        activity_score(t),
    }
    total = sum(WEIGHTS[k] * comps[k] for k in WEIGHTS)
    return {
        "handle": t.handle,
        "score": round(100 * total, 1),
        "components": {k: round(v, 3) for k, v in comps.items()},
    }


def rank(traders):
    return sorted((score(t) for t in traders),
                  key=lambda r: r["score"], reverse=True)
