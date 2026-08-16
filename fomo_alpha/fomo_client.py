"""Fomo read-only client.

The routes and JSON shapes come from YOUR spike. fomo_spike_analyzer.py prints
the real read-only endpoints it saw. Steps:
  1. Put the base + paths into config.FOMO_*.
  2. Adjust the key names in _to_trader() to match the real response JSON.
Everything above this layer (scoring, fingerprinting) already works.
"""
import requests
from . import config
from .models import Trader, Position


class FomoClient:
    def __init__(self, session_token=None, base=None):
        self.base = base or config.FOMO_API_BASE
        self.token = session_token or config.FOMO_SESSION_TOKEN
        self.s = requests.Session()
        # Fomo's edge rejects requests that don't look like the web app (403),
        # even on public endpoints. Present browser-like headers so reads pass.
        self.s.headers.update({
            "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/151.0.0.0 Safari/537.36"),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": "https://fomo.family",
            "Referer": "https://fomo.family/",
        })
        if self.token:
            self.s.headers[config.FOMO_AUTH_HEADER] = self.token

    def _get(self, path, **params):
        r = self.s.get(self.base + path, params=params, timeout=30)
        r.raise_for_status()
        return r.json()

    def leaderboard(self, window="24h", limit=50):
        data = self._get(config.FOMO_LEADERBOARD_PATH, window=window, limit=limit)
        return [self._to_trader(x) for x in _rows(data)]

    def user_swaps(self, user_id):
        """A user's trade history — the copy-signal source. Public, no auth.
        Returns the raw JSON; feed it to fomo_signals.signals_from_response()."""
        return self._get(f"/v2/users/{user_id}/swaps")

    def user_balances(self, user_id):
        """A user's current positions. Public, no auth."""
        return self._get(f"/v2/users/{user_id}/balances")

    def profile(self, handle):
        return self._to_trader(self._get(config.FOMO_PROFILE_PATH.format(handle=handle)))

    # ---- map real JSON -> Trader (KEYS ARE PLACEHOLDERS; fix from your capture) ----
    def _to_trader(self, x):
        return Trader(
            handle=x.get("handle") or x.get("username", ""),
            display_name=x.get("displayName", ""),
            portfolio_usd=_f(x.get("portfolioUsd") or x.get("value")),
            avg_hold_hours=_f(x.get("avgHoldHours")) if x.get("avgHoldHours") is not None else None,
            trade_count=int(x.get("tradeCount") or 0),
            followers=int(x.get("followers") or 0),
            win_rate=_f(x.get("winRate")) if x.get("winRate") is not None else None,
            equity_curve=list(x.get("equityCurve") or []),
            positions=[
                Position(symbol=p.get("symbol", ""), amount=_f(p.get("amount")),
                         mint=p.get("mint"), usd_value=_f(p.get("usd")),
                         pct_gain=_f(p.get("pctGain")) if p.get("pctGain") is not None else None)
                for p in (x.get("positions") or [])
            ],
        )


def _rows(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("data", "results", "leaderboard", "traders"):
            if k in data:
                return data[k]
    return []


def _f(v):
    try:
        return float(v)
    except Exception:
        return 0.0
