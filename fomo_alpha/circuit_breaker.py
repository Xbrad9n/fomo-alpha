"""Circuit breakers — the guardrails that make unattended trading survivable.

An unsupervised bot can drain a wallet in ways a human never would: a runaway
loop firing hundreds of trades, piling into every signal at once, or hammering a
broken endpoint. These limits cap the damage. The executor consults the breaker
before every trade and records every outcome.

Design choices:
  * DAILY SPEND CAP is the core loss limit. For memecoins, worst-case loss on a
    position is ~100% (it rugs to zero). So capping how much SOL you can *deploy*
    per day caps your worst-case daily loss. No PnL math required — robust.
  * State persists to a JSON file and resets at UTC midnight, so a restart can't
    reset your limits and start the damage over.
  * A tripped breaker HALTS for the rest of the day. Manual reset is deliberate.
"""
import json
import os
from dataclasses import dataclass, asdict
from datetime import datetime, timezone

DEFAULT_STATE = "fomo_breaker.json"


@dataclass
class BreakerConfig:
    daily_spend_cap_sol: float = 0.10    # max SOL deployable per day (= worst-case daily loss)
    max_open_positions: int = 3          # concurrent positions
    max_deployed_sol: float = 0.10       # SOL across all open positions at once
    max_trades_per_day: int = 10         # total buys+sells per day
    max_consecutive_fails: int = 3       # halt after this many errors in a row


class CircuitBreaker:
    def __init__(self, cfg=None, state_path=DEFAULT_STATE):
        self.cfg = cfg or BreakerConfig()
        self.path = state_path
        self.state = self._load()
        self._roll_day()

    # ------------------------------------------------------------- state io
    def _today(self):
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _fresh(self):
        return {"day": self._today(), "trades": 0, "spend_sol": 0.0,
                "open_positions": 0, "deployed_sol": 0.0,
                "consecutive_fails": 0, "halted": False, "halt_reason": ""}

    def _load(self):
        if os.path.exists(self.path):
            try:
                return json.load(open(self.path))
            except Exception:
                pass
        return self._fresh()

    def _save(self):
        try:
            json.dump(self.state, open(self.path, "w"), indent=2)
        except OSError:
            pass

    def _roll_day(self):
        if self.state.get("day") != self._today():
            keep_positions = self.state.get("open_positions", 0)
            keep_deployed = self.state.get("deployed_sol", 0.0)
            self.state = self._fresh()
            # carry open positions across the day boundary (they're still open)
            self.state["open_positions"] = keep_positions
            self.state["deployed_sol"] = keep_deployed
            self._save()

    # --------------------------------------------------------------- checks
    def can_open(self, size_sol):
        """May we open a new position of this size? Returns (ok, reason)."""
        self._roll_day()
        s = self.state
        if s["halted"]:
            return False, f"HALTED: {s['halt_reason']}"
        if s["consecutive_fails"] >= self.cfg.max_consecutive_fails:
            return self._halt(f"{s['consecutive_fails']} consecutive failures")
        if s["trades"] >= self.cfg.max_trades_per_day:
            return self._halt(f"daily trade cap ({self.cfg.max_trades_per_day}) reached")
        if s["spend_sol"] + size_sol > self.cfg.daily_spend_cap_sol:
            return self._halt(f"daily spend cap ({self.cfg.daily_spend_cap_sol} SOL) would be exceeded")
        if s["open_positions"] >= self.cfg.max_open_positions:
            return False, f"max open positions ({self.cfg.max_open_positions}) — skip, not halted"
        if s["deployed_sol"] + size_sol > self.cfg.max_deployed_sol:
            return False, f"max deployed ({self.cfg.max_deployed_sol} SOL) — skip, not halted"
        return True, "ok"

    def _halt(self, reason):
        self.state["halted"] = True
        self.state["halt_reason"] = reason
        self._save()
        return False, f"HALTED: {reason}"

    # -------------------------------------------------------------- records
    def record_open(self, size_sol):
        self.state["trades"] += 1
        self.state["spend_sol"] = round(self.state["spend_sol"] + size_sol, 6)
        self.state["open_positions"] += 1
        self.state["deployed_sol"] = round(self.state["deployed_sol"] + size_sol, 6)
        self.state["consecutive_fails"] = 0
        self._save()

    def record_close(self, size_sol=0.0):
        self.state["trades"] += 1
        self.state["open_positions"] = max(0, self.state["open_positions"] - 1)
        self.state["deployed_sol"] = max(0.0, round(self.state["deployed_sol"] - size_sol, 6))
        self.state["consecutive_fails"] = 0
        self._save()

    def record_fail(self):
        self.state["consecutive_fails"] += 1
        if self.state["consecutive_fails"] >= self.cfg.max_consecutive_fails:
            self._halt(f"{self.state['consecutive_fails']} consecutive failures")
        self._save()

    def reset(self):
        """Manual reset — clears halt and daily counters. Deliberate action."""
        self.state = self._fresh()
        self._save()

    def status(self):
        self._roll_day()
        s = self.state
        return (f"Circuit breaker [{s['day']}]  "
                f"{'🛑 HALTED: ' + s['halt_reason'] if s['halted'] else '🟢 OK'}\n"
                f"  trades today   : {s['trades']}/{self.cfg.max_trades_per_day}\n"
                f"  spent today    : {s['spend_sol']}/{self.cfg.daily_spend_cap_sol} SOL\n"
                f"  open positions : {s['open_positions']}/{self.cfg.max_open_positions}\n"
                f"  deployed now   : {s['deployed_sol']}/{self.cfg.max_deployed_sol} SOL\n"
                f"  consecutive fails: {s['consecutive_fails']}/{self.cfg.max_consecutive_fails}")
