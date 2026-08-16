"""Auto-execute layer: turn a buy/sell Signal into a Jupiter swap on YOUR wallet.

Design priorities, in order: (1) don't lose money by accident, (2) be honest
about what it's doing, (3) actually trade.

SAFETY RAILS (all enforced here, not optional):
  * dry_run defaults to True. Nothing is signed or sent until you pass
    dry_run=False AND the wallet is loaded. Dry-run logs the exact trade it
    WOULD make so you can watch it behave first.
  * max_trade_sol is a HARD per-trade cap. Any requested size above it is
    clamped down (never up) and flagged.
  * Every buy is screened by honeypot.screen first. Verdict BLOCK -> refused.
    Verdict RISKY -> refused unless allow_risky=True.
  * stop_loss_pct arms an exit: check_stops() sells anything down that far.
  * Every action (dry or real) is appended to a trade log (jsonl) so you have
    a full paper trail.

This layer is Solana-only. Signals on other chains are ignored upstream.
"""
import json
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone

from . import jupiter
from . import honeypot

SOL_MINT = jupiter.WSOL
LAMPORTS = 1_000_000_000  # per SOL


@dataclass
class ExecConfig:
    dry_run: bool = True            # MUST be explicitly turned off to spend
    allow_risky: bool = False       # if True, RISKY (not BLOCK) tokens may buy
    max_trade_sol: float = 0.05     # hard cap per single trade, in SOL
    slippage_bps: int = 150         # 1.5% max slippage on swaps
    stop_loss_pct: float = 0.35     # exit a position down >=35% from entry
    priority_lamports: int = 50_000 # Jito/priority tip; small
    log_path: str = "fomo_trades.jsonl"


@dataclass
class Holding:
    mint: str
    symbol: str
    entry_sol: float          # SOL spent to enter
    tokens_raw: int           # token base units received (est. in dry-run)
    entry_ts: float
    decimals: int = 0


class Executor:
    def __init__(self, helius=None, keypair=None, cfg=None, jup_session=None, breaker=None):
        self.helius = helius
        self.kp = keypair
        self.cfg = cfg or ExecConfig()
        self.jup_session = jup_session
        self.breaker = breaker            # optional CircuitBreaker (safety limits)
        self.holdings = {}   # mint -> Holding

    # ---------------------------------------------------------------- logging
    def _log(self, record):
        record["ts_iso"] = datetime.now(timezone.utc).isoformat()
        try:
            with open(self.cfg.log_path, "a") as f:
                f.write(json.dumps(record) + "\n")
        except OSError:
            pass
        return record

    def _banner(self):
        return "DRY-RUN" if self.cfg.dry_run else "LIVE"

    # ------------------------------------------------------------------- buy
    def buy(self, mint, symbol, sol_amount):
        """Attempt to buy `sol_amount` SOL worth of `mint`. Returns a result dict."""
        # 1) hard cap — clamp down only, never up
        requested = float(sol_amount)
        size = min(requested, self.cfg.max_trade_sol)
        clamped = size < requested

        result = {"action": "buy", "mode": self._banner(), "mint": mint,
                  "symbol": symbol, "requested_sol": requested, "size_sol": size,
                  "clamped": clamped}

        if size <= 0:
            result.update(status="skipped", reason="size<=0")
            return self._log(result)

        # 1b) circuit breaker — the guardrail for unattended running
        if self.breaker is not None:
            ok_open, why = self.breaker.can_open(size)
            if not ok_open:
                result.update(status="refused", reason=f"circuit breaker: {why}")
                return self._log(result)

        # 2) honeypot screen — the gate that would have stopped FRENS
        if self.helius is not None:
            screen = honeypot.screen(mint, self.helius, jup_session=self.jup_session)
            result["screen"] = screen["verdict"]
            result["screen_detail"] = screen["checks"]
            if screen["verdict"] == "BLOCK":
                result.update(status="refused", reason="honeypot BLOCK")
                return self._log(result)
            if screen["verdict"] == "RISKY" and not self.cfg.allow_risky:
                result.update(status="refused", reason="honeypot RISKY (allow_risky=False)")
                return self._log(result)
        else:
            result["screen"] = "skipped (no helius client)"

        # 3) get a real quote SOL -> token
        lamports = int(size * LAMPORTS)
        ok, q = jupiter.quote(SOL_MINT, mint, lamports,
                              slippage_bps=self.cfg.slippage_bps,
                              session=self.jup_session)
        if not ok:
            result.update(status="refused", reason="no buy route", detail=q)
            return self._log(result)

        out_raw = int(q.get("outAmount", 0))
        result["expected_tokens_raw"] = out_raw
        result["price_impact_pct"] = q.get("priceImpactPct")

        # 4) dry-run stops here — record the intended trade, spend nothing
        if self.cfg.dry_run or self.kp is None:
            result.update(status="would_buy",
                          reason="dry_run" if self.cfg.dry_run else "no keypair loaded")
            self.holdings[mint] = Holding(mint, symbol, size, out_raw, time.time())
            if self.breaker is not None:
                self.breaker.record_open(size)
            return self._log(result)

        # 5) LIVE: build -> sign -> send
        sent = self._sign_and_send(q)
        result.update(sent)
        if sent.get("status") == "sent":
            self.holdings[mint] = Holding(mint, symbol, size, out_raw, time.time())
            if self.breaker is not None:
                self.breaker.record_open(size)
        elif sent.get("status") == "error" and self.breaker is not None:
            self.breaker.record_fail()
        return self._log(result)

    # ------------------------------------------------------------------ sell
    def sell(self, mint, symbol, tokens_raw):
        result = {"action": "sell", "mode": self._banner(), "mint": mint,
                  "symbol": symbol, "tokens_raw": int(tokens_raw)}
        ok, q = jupiter.quote(mint, SOL_MINT, int(tokens_raw),
                              slippage_bps=self.cfg.slippage_bps,
                              session=self.jup_session)
        if not ok:
            result.update(status="refused", reason="no sell route (stuck/honeypot)",
                          detail=q)
            return self._log(result)
        result["expected_sol_raw"] = q.get("outAmount")

        if self.cfg.dry_run or self.kp is None:
            result.update(status="would_sell",
                          reason="dry_run" if self.cfg.dry_run else "no keypair loaded")
            held = self.holdings.pop(mint, None)
            if self.breaker is not None:
                self.breaker.record_close(held.entry_sol if held else 0.0)
            return self._log(result)

        sent = self._sign_and_send(q)
        result.update(sent)
        if sent.get("status") == "sent":
            held = self.holdings.pop(mint, None)
            if self.breaker is not None:
                self.breaker.record_close(held.entry_sol if held else 0.0)
        elif sent.get("status") == "error" and self.breaker is not None:
            self.breaker.record_fail()
        return self._log(result)

    # ---------------------------------------------------------- stop-losses
    def check_stops(self, price_fn):
        """price_fn(mint, tokens_raw) -> current SOL value (raw lamports).
        Sells any holding whose value dropped >= stop_loss_pct below entry."""
        actions = []
        for mint, h in list(self.holdings.items()):
            cur_lamports = price_fn(mint, h.tokens_raw)
            if cur_lamports is None:
                continue
            cur_sol = cur_lamports / LAMPORTS
            drop = 1.0 - (cur_sol / h.entry_sol) if h.entry_sol else 0.0
            if drop >= self.cfg.stop_loss_pct:
                actions.append(self.sell(mint, h.symbol, h.tokens_raw))
        return actions

    # ------------------------------------------------------- sign + send tx
    def _sign_and_send(self, quote_response):
        """Build the swap from a quote, sign with self.kp, send via Helius RPC."""
        try:
            from solders.transaction import VersionedTransaction
            from solders.keypair import Keypair  # noqa: F401 (type hint clarity)
            import base64
        except ImportError:
            return {"status": "error", "reason": "solders not installed (pip install solders base58)"}

        ok, tx_b64 = jupiter.build_swap(
            quote_response, self.kp.pubkey(),
            priority_lamports=self.cfg.priority_lamports,
            session=self.jup_session)
        if not ok:
            return {"status": "error", "reason": "build_swap failed", "detail": tx_b64}

        try:
            raw = base64.b64decode(tx_b64)
            unsigned = VersionedTransaction.from_bytes(raw)
            signed = VersionedTransaction(unsigned.message, [self.kp])
            signed_b64 = base64.b64encode(bytes(signed)).decode()
        except Exception as e:
            return {"status": "error", "reason": f"sign failed: {e}"}

        try:
            sig = self.helius.rpc("sendTransaction",
                                  [signed_b64,
                                   {"encoding": "base64",
                                    "skipPreflight": False,
                                    "maxRetries": 3}])
        except Exception as e:
            return {"status": "error", "reason": f"send failed: {e}"}
        if not sig:
            return {"status": "error", "reason": "no signature returned"}
        return {"status": "sent", "txid": sig}
