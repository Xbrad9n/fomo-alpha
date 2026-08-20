"""CLI for the discovery engine.

  python3 -m fomo_alpha.run score sample_trader.json
  python3 -m fomo_alpha.run fingerprint sample_positions.json   # needs HELIUS_API_KEY
"""
import argparse
import json
import sys

from .models import Trader
from .scorer import score


def cmd_score(args):
    d = json.load(open(args.file))
    t = Trader(
        handle=d.get("handle", "?"),
        avg_hold_hours=d.get("avg_hold_hours"),
        trade_count=d.get("trade_count", 0),
        win_rate=d.get("win_rate"),
        equity_curve=d.get("equity_curve", []),
    )
    print(json.dumps(score(t), indent=2))


def cmd_fingerprint(args):
    from .fingerprint import resolve_address
    from .helius import Helius
    positions = json.load(open(args.file))     # [{"mint":..,"amount":..}, ...]
    addr, dbg = resolve_address(positions, Helius())
    print(json.dumps({"address": addr, "debug": dbg}, indent=2))


def cmd_resolve(args):
    from .resolver import resolve_mint
    print(json.dumps(resolve_mint(args.symbol, args.name), indent=2))


def cmd_screen(args):
    from .honeypot import screen
    from .helius import Helius
    print(json.dumps(screen(args.mint, Helius()), indent=2))


def cmd_identify(args):
    """Full pipeline: Fomo positions -> resolve mints -> on-chain wallet."""
    from .resolver import enrich_positions
    from .fingerprint import resolve_address
    from .helius import Helius
    positions = json.load(open(args.file))   # [{"symbol","name","amount"}, ...]
    enrich_positions(positions)
    addr, dbg = resolve_address(positions, Helius())
    print(json.dumps({
        "address": addr, "debug": dbg,
        "resolved_positions": [
            {"symbol": p.get("symbol"), "mint": p.get("mint"),
             "confidence": p.get("mint_confidence"),
             "ambiguous": p.get("mint_ambiguous")} for p in positions],
    }, indent=2))


def cmd_wallet_new(args):
    from . import wallet
    pk = wallet.generate(overwrite=args.overwrite)
    print("New wallet created.")
    print(f"Public key: {pk}")
    print("\nFund THIS address with your POC bankroll (small!). "
          "The secret stays in ~/.fomo_wallet.json, owner-read-only.")


def cmd_wallet_info(args):
    from . import wallet
    print(wallet.info())


def cmd_drybuy(args):
    """Run the executor against a REAL token in dry-run: real screen, real
    quote, zero spend. Proves the whole path on a live mint safely."""
    from .helius import Helius
    from .executor import Executor, ExecConfig
    cfg = ExecConfig(dry_run=True, max_trade_sol=args.max_sol)
    ex = Executor(helius=Helius(), keypair=None, cfg=cfg)
    r = ex.buy(args.mint, args.symbol, args.sol)
    print(json.dumps(r, indent=2, default=str))


def cmd_copy(args):
    """Pull a user's real swaps -> filter to Solana buys -> run each through the
    executor in DRY-RUN. The full discovery->signal->screen->decide loop, safely."""
    from .fomo_client import FomoClient
    from .fomo_signals import signals_from_response
    from .helius import Helius
    from .executor import Executor, ExecConfig
    fc = FomoClient()
    resp = fc.user_swaps(args.user_id)
    sigs, skipped = signals_from_response(resp, action_filter="buy", min_usd=args.min_usd)
    print(f"Pulled swaps for {args.user_id[:8]}…  "
          f"actionable Solana buys: {len(sigs)}  |  skipped: {len(skipped)}")
    if skipped:
        offchain = sum(1 for s in skipped if not s.actionable and s.action == "buy")
        print(f"  ({offchain} buys skipped as off-Solana / wrong chain)")
    if not sigs:
        print("No Solana-actionable buys in this swap history. That's expected if "
              "the trader is trading cross-chain — try another user.")
        return
    ex = Executor(helius=Helius(), keypair=None,
                  cfg=ExecConfig(dry_run=True, max_trade_sol=args.max_sol))
    print("\nRunning each through the executor (DRY-RUN, no spend):")
    for s in sigs:
        r = ex.buy(s.mint, s.mint[:6], args.size_sol)
        print(f"  {s.mint[:12]}…  screen={r.get('screen'):5}  -> {r['status']}")


def cmd_be_probe(args):
    """Dump the real Birdeye response shapes so we map fields to reality."""
    from .birdeye import Birdeye
    from .onchain_discovery import probe_shapes
    probe_shapes(Birdeye(), sample_mint=args.mint)


def cmd_smartmoney(args):
    """Discover smart-money wallets: trending tokens -> top traders -> aggregate."""
    from .birdeye import Birdeye
    from .onchain_discovery import discover_smart_money
    import json, sys

    def progress(i, total, sym, n_traders, n_wallets):
        print(f"  [{i:>2}/{total}] {sym:<10} +{n_traders:>2} traders  "
              f"(pool: {n_wallets} wallets)", flush=True)

    print(f"Scanning {args.tokens} trending tokens (paced for the free tier — "
          f"pauses are normal)…\n")
    try:
        ranked = discover_smart_money(Birdeye(), n_tokens=args.tokens,
                                      traders_per_token=args.per_token,
                                      time_frame=args.time_frame,
                                      on_progress=progress)
    except KeyboardInterrupt:
        print("\nStopped early — showing what was found so far.\n")
        ranked = []

    if not ranked:
        print("No candidates yet. Try again, or lower --tokens if the free tier "
              "is throttling hard.")
        return

    repeats = [r for r in ranked if r["appearances"] >= 2]
    print(f"\nSmart-money candidates — {len(ranked)} wallets, "
          f"{len(repeats)} appear in 2+ tokens (the ones that matter):\n")

    if args.veterans:
        from .onchain_discovery import enrich_with_history
        from .helius import Helius
        print(f"Checking track records + realized PnL of top {args.top} via "
              f"Helius (veteran = {args.min_days}+ days, 5+ tokens)…\n")
        ranked = enrich_with_history(ranked, Helius(), top_n=args.top,
                                     min_days=args.min_days)
        for i, r in enumerate(ranked, 1):
            if r.get("profitable_veteran"):
                tag = "💰 PROFITABLE VET"
            elif r.get("veteran"):
                tag = "🏆 VETERAN"
            else:
                tag = "   new/thin"
            nr = r.get("net_realized")
            nr_str = f"realized ${nr}" if nr is not None else "realized n/a"
            print(f"{i:>2}. {tag}  {r['wallet']}")
            print(f"     {r.get('active_days',0)}d active | "
                  f"{r.get('distinct_tokens',0)} tokens | {nr_str} | "
                  f"{r.get('history_verdict','')}")
    else:
        for i, r in enumerate(ranked[:args.top], 1):
            star = " ⭐" if r["appearances"] >= 2 else ""
            print(f"{i:>2}. {r['wallet']}{star}")
            print(f"     appears in {r['appearances']} token(s) | "
                  f"pnl ${r['total_pnl']} | vol ${r['total_volume']}")

    with open("smart_money.json", "w") as f:
        json.dump(ranked, f, indent=2)
    print(f"\nFull list saved -> smart_money.json ({len(ranked)} wallets)")


def cmd_inspect(args):
    """Assess a wallet's swap history: skill signal vs one-off luck."""
    from .helius import Helius
    from .wallet_inspect import inspect_wallet
    r = inspect_wallet(args.address, Helius(), max_tx=args.max_tx)
    print(f"Wallet: {r['wallet']}")
    print(f"  swaps seen     : {r['swaps_seen']}")
    print(f"  distinct tokens: {r['distinct_tokens']}")
    print(f"  buys / sells   : {r['buys']} / {r['sells']}")
    print(f"  active span    : {r['active_days']} days")
    if r["top_tokens"]:
        print(f"  most-traded    : " +
              ", ".join(f"{m[:6]}…x{c}" for m, c in r["top_tokens"]))
    print(f"\n  VERDICT: {r['verdict']}")
    print(f"  {r['note']}")


def cmd_watch(args):
    """Mirror one or more wallets' trades: poll -> detect buys AND sells -> screen ->
    executor. Dry-run by default. --live (with --yes-live) trades real SOL, all safety
    on. Multiple addresses share ONE Executor/CircuitBreaker in this single process, so
    the daily cap etc. apply to the combined total across all watched wallets, not per
    wallet — this is deliberate (avoids two processes racing on the same breaker file)."""
    import time
    from .helius import Helius
    from .executor import Executor, ExecConfig
    from .watcher import trade_signals_from_txns
    from .circuit_breaker import CircuitBreaker, BreakerConfig

    addresses = args.addresses

    # ---- live-mode gating + safety ----
    live = getattr(args, "live", False)
    kp = None
    if live:
        if not args.yes_live:
            print("⚠️  --live spends REAL SOL. Re-run with --live --yes-live to confirm.")
            return
        from .wallet import load, pubkey
        pk = pubkey()
        if pk is None:
            print("No wallet found. Create one first: wallet-new")
            return
        kp = load()
        args.replay = 0   # SAFETY: never replay stale history with real money
        print("=" * 60)
        print(f"🔴 LIVE MODE — real SOL from {pk}")
        print(f"   Only NEW trades will be copied (no history replay).")
        print(f"   Watching {len(addresses)} wallet(s): "
              + ", ".join(a[:8] for a in addresses))
        print(f"   Caps (COMBINED across all watched wallets): {args.size_sol} SOL/trade, "
              f"{args.daily_cap} SOL/day, {args.max_positions} positions, "
              f"stop-loss {int(args.stop_loss*100)}%.")
        print("=" * 60)

    h = Helius()
    breaker = CircuitBreaker(BreakerConfig(
        daily_spend_cap_sol=args.daily_cap,
        max_deployed_sol=args.daily_cap,
        max_open_positions=args.max_positions,
        max_trades_per_day=args.max_trades))
    ex = Executor(helius=h, keypair=kp,
                  cfg=ExecConfig(dry_run=not live, max_trade_sol=args.max_sol,
                                 stop_loss_pct=args.stop_loss),
                  breaker=breaker)
    print(breaker.status() + "\n")
    print(f"Active stop-loss: exits any position down >= {int(args.stop_loss*100)}% "
          f"from entry (checked every cycle).\n")

    from . import jupiter
    def price_fn(mint, tokens_raw):
        """Current SOL value (lamports) of a holding, via a live Jupiter sell-quote."""
        ok, q = jupiter.quote(mint, jupiter.WSOL, int(tokens_raw))
        if not ok:
            return None
        try:
            return int(q.get("outAmount", 0))
        except Exception:
            return None

    def run_stops(label):
        acts = ex.check_stops(price_fn)
        for a in acts:
            print(f"  {label} STOP {a['mint'][:12]}  -> {a['status']} "
                  f"(stop-loss: down past {int(args.stop_loss*100)}%)")

    def process(sig, label, src):
        if not sig.mint:
            return
        tag = f"{label}[{src[:6]}]"
        if sig.action == "buy":
            if sig.mint in ex.holdings:
                print(f"  {tag} BUY  {sig.mint[:12]}  already holding - skip")
                return
            r = ex.buy(sig.mint, sig.mint[:6], args.size_sol)
            print(f"  {tag} BUY  {sig.mint[:12]}  screen={r.get('screen','?'):5} -> {r['status']}")
        else:  # sell - only mirror if WE hold it
            held = ex.holdings.get(sig.mint)
            if not held:
                print(f"  {tag} SELL {sig.mint[:12]}  they exited, we don't hold it - skip")
                return
            r = ex.sell(sig.mint, sig.mint[:6], held.tokens_raw)
            print(f"  {tag} SELL {sig.mint[:12]}  -> {r['status']} (mirrored their exit)")

    seen = {}  # address -> set of seen tx signatures
    for addr in addresses:
        try:
            txns = h.address_transactions(addr, tx_type="SWAP", limit=25) or []
        except Exception as e:
            # An API outage at startup must not crash the process - under
            # launchd's KeepAlive this would crash-loop forever. Fall back to
            # an empty baseline (all future signals treated as new) instead.
            print(f"  [WARN] couldn't fetch baseline for {addr[:8]}: "
                  f"{type(e).__name__}: {e} — starting with an empty baseline.")
            txns = []
        seen[addr] = {tx.get("signature") for tx in txns}

        if args.replay > 0 and txns:
            recent = list(reversed(trade_signals_from_txns(txns, addr)))
            recent = recent[-args.replay * 2:]   # oldest first, room for buys+sells
            print(f"Replaying recent trades from {addr[:8]} through the full mirror (DRY-RUN):\n")
            for s in recent:
                process(s, "REPLAY", addr)
            run_stops("REPLAY")
            print(f"\n  open positions after replay: {len(ex.holdings)}")

    if args.once:
        print("\nBaseline set (--once). Full mirror + stop-loss verified - no live polling.")
        return

    print(f"\nWatching {len(addresses)} wallet(s) every {args.interval}s: "
          + ", ".join(a[:8] for a in addresses) + "  (Ctrl+C to stop)\n")

    from datetime import datetime, timezone
    def heartbeat(last_error=None):
        try:
            json.dump({
                "ts_iso": datetime.now(timezone.utc).isoformat(),
                "interval": args.interval,
                "addresses": addresses,
                "live": live,
                "last_error": last_error,
            }, open("fomo_heartbeat.json", "w"))
        except OSError:
            pass

    heartbeat()
    try:
        while True:
            time.sleep(args.interval)
            cycle_error = None
            for addr in addresses:
                try:
                    txns = h.address_transactions(addr, tx_type="SWAP", limit=25) or []
                    new = [tx for tx in txns if tx.get("signature") not in seen[addr]]
                    for tx in reversed(new):     # oldest first
                        seen[addr].add(tx.get("signature"))
                        for s in trade_signals_from_txns([tx], addr):
                            process(s, "NEW", addr)
                except Exception as e:
                    # A transient API hiccup (timeout, 5xx, etc.) must never kill an
                    # unattended live loop - log it and keep polling the other wallets.
                    cycle_error = f"{addr[:8]}: {type(e).__name__}: {e}"
                    print(f"  [WARN] poll error on {addr[:8]}: {type(e).__name__}: {e}")
            try:
                run_stops("NEW")         # check downside protection every cycle
            except Exception as e:
                cycle_error = f"stop-loss check: {type(e).__name__}: {e}"
                print(f"  [WARN] stop-loss check error: {type(e).__name__}: {e}")
            heartbeat(cycle_error)
    except KeyboardInterrupt:
        print("\nStopped watching.")
    finally:
        heartbeat("process stopped")


def cmd_whatif(args):
    """Pure hindsight: replay the spec-trade exit rule against real historical
    prices for tokens we DIDN'T buy, using the same entry time/size, and show
    what would have happened. Never touches a wallet."""
    import os
    import time
    from datetime import datetime, timezone
    from .whatif import run_whatif

    since_ts = None
    if args.since:
        since_ts = int(datetime.fromisoformat(args.since).timestamp())
    elif os.path.exists(args.state_file):
        try:
            st = json.load(open(args.state_file))
            since_ts = int(datetime.fromisoformat(st["started_ts"]).timestamp())
            print(f"(using entry time from {args.state_file}: {st['started_ts']})")
        except Exception:
            pass
    if since_ts is None:
        print("No --since given and no readable state file — pass --since <ISO timestamp>.")
        return

    candidates = {}
    for tok in args.token:
        if ":" not in tok:
            print(f"Skipping bad --token '{tok}' (want SYMBOL:MINT)")
            continue
        sym, mint = tok.split(":", 1)
        candidates[sym] = mint
    if not candidates:
        print("No valid --token SYMBOL:MINT entries given.")
        return

    now_ts = int(time.time())
    elapsed_min = (now_ts - since_ts) / 60
    print(f"Replaying {len(candidates)} token(s) since "
          f"{datetime.fromtimestamp(since_ts, tz=timezone.utc).isoformat()} "
          f"({elapsed_min:.1f} min of real price data) with {args.sol} SOL entries,\n"
          f"tier1 {int(args.tier1_frac*100)}% off at +{int(args.tier1_gain*100)}%, "
          f"trailing {int(args.trail_dd*100)}% off peak, hard stop-loss -{int(args.stop_loss*100)}%.\n")
    if elapsed_min < 60:
        print("⚠️  Under an hour of price history — treat this as an early read, "
              "not a real backtest. Re-run later for a meaningful comparison.\n")

    results = run_whatif(candidates, since_ts, now_ts, entry_sol=args.sol,
                          tier1_gain=args.tier1_gain, tier1_frac=args.tier1_frac,
                          trail_dd=args.trail_dd, stop_loss=args.stop_loss)
    for sym, r in sorted(results.items(), key=lambda kv: kv[1].get("total_return_pct", -999), reverse=True):
        if r.get("outcome") == "insufficient data":
            print(f"  {sym:12} — insufficient price data")
            continue
        print(f"  {sym:12} price {r['price_change_pct']:+6.2f}%  ->  "
              f"return {r['total_return_pct']:+6.2f}%  ({r['outcome']}"
              f"{', tier1 hit' if r['tier1_hit'] else ''})")


def cmd_scalptrade(args):
    """One fast entry + a fixed exit: take-profit, stop-loss, or a hard time
    limit, whichever hits first - no tiers, no trailing, single all-or-
    nothing sell. Built for short (minutes, not days) momentum scalps.
    Independent of the copy-bot's circuit breaker, same as spec-trade."""
    import os
    import time
    from datetime import datetime, timezone
    from .helius import Helius
    from .wallet import load, pubkey
    from .executor import Executor, ExecConfig
    from . import jupiter
    from .honeypot import screen as honeypot_screen
    from .scalp_screen import scalp_screen

    if not args.yes_live:
        print("⚠️  This spends REAL SOL. Re-run with --yes-live to confirm.")
        print(f"     {args.sol} SOL of {args.symbol} ({args.mint}), "
              f"take-profit +{int(args.take_profit*100)}%, "
              f"stop-loss -{int(args.stop_loss*100)}%, "
              f"hard time limit {args.max_seconds}s.")
        return

    pk = pubkey()
    if pk is None:
        print("No wallet found. Create one first: wallet-new")
        return
    kp = load()
    h = Helius()
    ex = Executor(helius=h, keypair=kp,
                  cfg=ExecConfig(dry_run=False, max_trade_sol=max(args.sol, args.max_sol),
                                 slippage_bps=args.slippage_bps))

    print(f"Pre-buy screen: honeypot filter + scalp checks (bundler coordination, "
          f"LP-safety heuristic) on {args.symbol} ({args.mint[:8]})…")
    hp = honeypot_screen(args.mint, h)
    sc = scalp_screen(args.mint, h)
    print(f"  honeypot: {hp['verdict']}")
    print(f"  scalp screen: {sc['verdict']}  bundler={sc['bundler']['detail']}")
    print(f"                lp_heuristic={sc['lp_heuristic']['detail']}")
    if hp["verdict"] == "BLOCK":
        print("\nRefused: honeypot filter BLOCK. Nothing spent.")
        return
    if sc["verdict"] == "BLOCK":
        print("\nRefused: scalp screen BLOCK (bundler-coordination signal detected "
              f"- {sc['bundler']['detail']}). Nothing spent.")
        return
    if sc["verdict"] == "WARN":
        print("\n⚠️  WARN: LP lock/burn status unverified at our API tier - "
              "proceeding anyway per --yes-live, but this is a real unknown, not a clean bill.")

    print(f"\nLIVE buy: {args.sol} SOL of {args.symbol} ({args.mint[:8]}) from {pk[:8]}…")
    r = ex.buy(args.mint, args.symbol, args.sol)
    print(json.dumps(r, indent=2, default=str))
    if r.get("status") != "sent":
        print("\nNot sent — refused by the honeypot screen or no route. Nothing spent.")
        return
    print(f"\n✅ Entry sent. https://solscan.io/tx/{r['txid']}")

    entry_sol = r["size_sol"]
    tokens_raw = None
    decimals = 0
    for attempt in range(6):
        time.sleep(3)
        try:
            raw, dec = h.token_balance(pk, args.mint)
            if raw and raw > 0:
                tokens_raw, decimals = raw, dec
                break
        except Exception:
            pass
    if not tokens_raw:
        print("\n⚠️  Could not confirm on-chain token balance after the buy — "
              "check solscan manually. Not starting the exit monitor.")
        return

    start_time = time.time()
    state = {
        "mint": args.mint, "symbol": args.symbol, "decimals": decimals,
        "entry_sol_total": entry_sol, "tokens_raw": tokens_raw,
        "take_profit": args.take_profit, "stop_loss": args.stop_loss,
        "max_seconds": args.max_seconds,
        "started_ts": datetime.now(timezone.utc).isoformat(),
    }

    def save_state(extra=None):
        s = dict(state)
        if extra:
            s.update(extra)
        try:
            json.dump(s, open(args.state_file, "w"), indent=2, default=str)
        except OSError:
            pass

    save_state()
    print(f"\nHolding confirmed: {tokens_raw} raw units ({decimals} decimals). "
          f"Scalp window open: {args.max_seconds}s, checking every {args.interval}s.\n"
          f"  take-profit: +{int(args.take_profit*100)}%\n"
          f"  stop-loss:   -{int(args.stop_loss*100)}%\n"
          f"  hard exit at {args.max_seconds}s regardless of price\n"
          f"Ctrl+C to stop (position stays open; state saved to {args.state_file}).\n")

    try:
        while True:
            time.sleep(args.interval)
            elapsed = time.time() - start_time
            try:
                ok, q = jupiter.quote(args.mint, jupiter.WSOL, tokens_raw,
                                      slippage_bps=args.slippage_bps)
                if not ok:
                    print(f"  [WARN] no sell-quote route this cycle ({elapsed:.0f}s elapsed): {q}")
                    if elapsed >= args.max_seconds:
                        print("  time limit hit with no sell route available — keep trying next cycle.")
                    continue
                cur_sol = int(q.get("outAmount", 0)) / 1_000_000_000
                pnl_pct = (cur_sol / entry_sol - 1) * 100 if entry_sol else 0.0
                print(f"  t={elapsed:.0f}s  value={cur_sol:.5f} SOL  pnl={pnl_pct:+.1f}%")

                reason = None
                if pnl_pct / 100 >= args.take_profit:
                    reason = "TAKE PROFIT"
                elif pnl_pct / 100 <= -args.stop_loss:
                    reason = "STOP LOSS"
                elif elapsed >= args.max_seconds:
                    reason = "TIME LIMIT"

                if reason:
                    r = ex.sell(args.mint, args.symbol, tokens_raw)
                    print(f"  🏁 {reason} ({pnl_pct:+.1f}% at t={elapsed:.0f}s) -> "
                          f"{r.get('status')}  {json.dumps(r, default=str)}")
                    save_state({"closed_ts": datetime.now(timezone.utc).isoformat(),
                               "closed_reason": reason, "closed_pnl_pct": round(pnl_pct, 2)})
                    break
            except Exception as e:
                print(f"  [WARN] monitor cycle error at t={elapsed:.0f}s: {type(e).__name__}: {e}")
                if elapsed >= args.max_seconds:
                    print("  past the time limit during an error — will force-exit next clean cycle.")
    except KeyboardInterrupt:
        print("\nMonitor stopped (Ctrl+C) — position left open, state saved. "
              f"No --resume for scalp-trade yet; check {args.state_file} and solscan.")
        return

    print("\nPosition closed.")


def cmd_spectrade(args):
    """One speculative entry + an automated tiered exit: sell a fraction at a
    profit target (de-risk / lock in gains), let the rest ride with a trailing
    stop, hard stop-loss active the whole time. Independent of the copy-bot's
    circuit breaker (no shared state file) - this is a standalone position."""
    import os
    import time
    from datetime import datetime, timezone
    from .helius import Helius
    from .wallet import load, pubkey
    from .executor import Executor, ExecConfig
    from . import jupiter

    h = Helius()
    pk = pubkey()
    if pk is None:
        print("No wallet found. Create one first: wallet-new")
        return
    kp = load()
    ex = Executor(helius=h, keypair=kp,
                  cfg=ExecConfig(dry_run=False, max_trade_sol=max(args.sol or 0, args.max_sol),
                                 slippage_bps=args.slippage_bps))

    if args.resume:
        if not os.path.exists(args.state_file):
            print(f"--resume given but {args.state_file} doesn't exist — nothing to resume.")
            return
        state = json.load(open(args.state_file))
        if state.get("tokens_raw_remaining", 0) <= 0:
            print(f"{args.state_file} shows this position already closed — nothing to resume.")
            return
        p = state["params"]
        print(f"Resuming existing position from {args.state_file}: "
              f"{state['symbol']} ({state['mint'][:8]}), "
              f"{state['tokens_raw_remaining']} raw units remaining, "
              f"tier1_done={state['tier1_done']}. No new buy — monitoring only.\n"
              f"Rule (from saved state, not CLI flags): tier1 {int(p['tier1_frac']*100)}% off "
              f"at +{int(p['tier1_gain']*100)}%, trailing {int(p['trail_dd']*100)}% off peak, "
              f"hard stop-loss -{int(p['stop_loss']*100)}%.\n")
    else:
        if args.sol is None:
            print("--sol is required unless --resume is set.")
            return
        if not args.yes_live:
            print("⚠️  This spends REAL SOL. Re-run with --yes-live to confirm.")
            print(f"     {args.sol} SOL of {args.symbol} ({args.mint}), "
                  f"tier1 {int(args.tier1_frac*100)}% off at +{int(args.tier1_gain*100)}%, "
                  f"trailing stop {int(args.trail_dd*100)}% off peak, "
                  f"hard stop-loss -{int(args.stop_loss*100)}%.")
            return

        print(f"LIVE buy: {args.sol} SOL of {args.symbol} ({args.mint[:8]}) from {pk[:8]}… "
              f"(screening first)…")
        r = ex.buy(args.mint, args.symbol, args.sol)
        print(json.dumps(r, indent=2, default=str))
        if r.get("status") != "sent":
            print("\nNot sent — refused by the safety screen or no route. Nothing spent.")
            return
        print(f"\n✅ Entry sent. https://solscan.io/tx/{r['txid']}")

        # get REAL post-fill holdings rather than trust the pre-trade quote estimate
        entry_sol = r["size_sol"]
        tokens_raw = None
        decimals = 0
        for attempt in range(6):
            time.sleep(3)
            try:
                raw, dec = h.token_balance(pk, args.mint)
                if raw and raw > 0:
                    tokens_raw, decimals = raw, dec
                    break
            except Exception:
                pass
        if not tokens_raw:
            print("\n⚠️  Could not confirm on-chain token balance after the buy — "
                  "check solscan manually. Not starting the auto-exit monitor "
                  "(would have no accurate holding to track).")
            return

        entry_sol_per_unit = entry_sol / tokens_raw
        state = {
            "mint": args.mint, "symbol": args.symbol, "decimals": decimals,
            "entry_sol_total": entry_sol, "entry_sol_per_unit": entry_sol_per_unit,
            "tokens_raw_remaining": tokens_raw, "tier1_done": False,
            "peak_sol_since_tier1": None,
            "params": {"tier1_gain": args.tier1_gain, "tier1_frac": args.tier1_frac,
                       "trail_dd": args.trail_dd, "stop_loss": args.stop_loss},
            "started_ts": datetime.now(timezone.utc).isoformat(),
        }
        print(f"\nHolding confirmed: {tokens_raw} raw units ({decimals} decimals). "
              f"Starting auto-exit monitor, checking every {args.interval}s.\n"
              f"  tier1: sell {int(args.tier1_frac*100)}% at +{int(args.tier1_gain*100)}% gain\n"
              f"  trail: after tier1, exit rest if it pulls back {int(args.trail_dd*100)}% from peak\n"
              f"  hard stop-loss: -{int(args.stop_loss*100)}% from entry, active throughout\n"
              f"Ctrl+C to stop (position stays open; state saved to {args.state_file}).\n")

    # source the live rule from the saved state, not CLI args - this is what
    # makes --resume safe even if invoked with different flags than the
    # original run
    mint, symbol = state["mint"], state["symbol"]
    p = state["params"]
    tier1_gain, tier1_frac = p["tier1_gain"], p["tier1_frac"]
    trail_dd, stop_loss = p["trail_dd"], p["stop_loss"]

    def save_state(extra=None):
        s = dict(state)
        if extra:
            s.update(extra)
        try:
            json.dump(s, open(args.state_file, "w"), indent=2, default=str)
        except OSError:
            pass

    save_state()

    try:
        while True:
            time.sleep(args.interval)
            try:
                ok, q = jupiter.quote(mint, jupiter.WSOL,
                                      state["tokens_raw_remaining"],
                                      slippage_bps=args.slippage_bps)
                if not ok:
                    print(f"  [WARN] no sell-quote route this cycle: {q}")
                    continue
                cur_sol = int(q.get("outAmount", 0)) / 1_000_000_000
                cost_basis = state["entry_sol_per_unit"] * state["tokens_raw_remaining"]
                pnl_pct = (cur_sol / cost_basis - 1) * 100 if cost_basis else 0.0

                if not state["tier1_done"]:
                    print(f"  value={cur_sol:.5f} SOL  pnl={pnl_pct:+.1f}%  (pre-tier1)")
                    if cur_sol <= cost_basis * (1 - stop_loss):
                        r = ex.sell(mint, symbol, state["tokens_raw_remaining"])
                        print(f"  🛑 HARD STOP hit -> {r.get('status')}  {json.dumps(r, default=str)}")
                        state["tokens_raw_remaining"] = 0
                        save_state()
                        break
                    if pnl_pct / 100 >= tier1_gain:
                        sell_amt = int(state["tokens_raw_remaining"] * tier1_frac)
                        r = ex.sell(mint, symbol, sell_amt)
                        print(f"  💰 TIER1 hit (+{pnl_pct:.1f}%) -> sold {int(tier1_frac*100)}% "
                              f"-> {r.get('status')}  {json.dumps(r, default=str)}")
                        if r.get("status") == "sent":
                            state["tokens_raw_remaining"] -= sell_amt
                            state["tier1_done"] = True
                            state["peak_sol_since_tier1"] = cur_sol * (1 - tier1_frac)
                            save_state()
                else:
                    peak = state["peak_sol_since_tier1"] or cur_sol
                    if cur_sol > peak:
                        peak = cur_sol
                        state["peak_sol_since_tier1"] = peak
                        save_state()
                    dd_from_peak = 1 - (cur_sol / peak) if peak else 0.0
                    print(f"  value={cur_sol:.5f} SOL  pnl={pnl_pct:+.1f}%  "
                          f"peak={peak:.5f}  dd_from_peak={dd_from_peak*100:.1f}%  (post-tier1)")
                    hard_stop = cur_sol <= cost_basis * (1 - stop_loss)
                    trail_stop = dd_from_peak >= trail_dd
                    if hard_stop or trail_stop:
                        reason = "HARD STOP" if hard_stop else "TRAILING STOP"
                        r = ex.sell(mint, symbol, state["tokens_raw_remaining"])
                        print(f"  🏁 {reason} hit -> {r.get('status')}  {json.dumps(r, default=str)}")
                        state["tokens_raw_remaining"] = 0
                        save_state()
                        break
            except Exception as e:
                print(f"  [WARN] monitor cycle error: {type(e).__name__}: {e}")
    except KeyboardInterrupt:
        print("\nMonitor stopped (Ctrl+C) — position left open, state saved. "
              f"Re-run with --resume to continue monitoring: "
              f"python3 -m fomo_alpha.run spec-trade {mint} {symbol} --resume --yes-live "
              f"--state-file {args.state_file}")
        return

    print("\nPosition closed. Final state:")
    print(json.dumps(state, indent=2, default=str))


def cmd_sendsol(args):
    """Send native SOL from the bot wallet to another address. Uses the
    PUBLIC Solana RPC, not Helius - a plain transfer needs nothing Helius-
    specific, and Helius may be quota-exhausted (as it was when this was
    written). Gated behind --yes-live like every other real-money command."""
    import base64
    import requests
    from .wallet import load, pubkey

    PUBLIC_RPC = "https://api.mainnet-beta.solana.com"
    FEE_LAMPORTS = 5000

    def rpc(method, params):
        r = requests.post(PUBLIC_RPC, json={"jsonrpc": "2.0", "id": "1",
                                             "method": method, "params": params},
                          timeout=30)
        r.raise_for_status()
        res = r.json()
        if "error" in res:
            raise RuntimeError(res["error"])
        return res.get("result")

    pk = pubkey()
    if pk is None:
        print("No wallet found.")
        return

    try:
        from solders.pubkey import Pubkey
        dest = Pubkey.from_string(args.destination)
    except Exception as e:
        print(f"Invalid destination address '{args.destination}': {e}")
        return

    bal_lamports = rpc("getBalance", [pk])["value"]
    bal_sol = bal_lamports / 1_000_000_000

    if args.amount is not None:
        amount_lamports = int(round(args.amount * 1_000_000_000))
    else:
        amount_lamports = bal_lamports - FEE_LAMPORTS

    if amount_lamports <= 0:
        print(f"Nothing to send — balance {bal_sol:.9f} SOL, "
              f"needs at least {FEE_LAMPORTS} lamports for the fee.")
        return
    if amount_lamports + FEE_LAMPORTS > bal_lamports:
        print(f"Amount + fee ({(amount_lamports + FEE_LAMPORTS)/1e9:.9f} SOL) "
              f"exceeds balance ({bal_sol:.9f} SOL).")
        return

    amount_sol = amount_lamports / 1_000_000_000
    leftover_sol = (bal_lamports - amount_lamports) / 1_000_000_000
    print(f"From: {pk}")
    print(f"To:   {args.destination}")
    print(f"Current balance: {bal_sol:.9f} SOL")
    print(f"Sending:         {amount_sol:.9f} SOL")
    print(f"Leaves behind:   {leftover_sol:.9f} SOL (fee + any remainder)")

    if not args.yes_live:
        print("\n⚠️  This is a REAL, irreversible transfer. Re-run with --yes-live to send.")
        return

    from solders.system_program import transfer, TransferParams
    from solders.message import Message
    from solders.transaction import Transaction
    from solders.hash import Hash

    kp = load()
    ix = transfer(TransferParams(from_pubkey=kp.pubkey(), to_pubkey=dest,
                                 lamports=amount_lamports))
    blockhash_res = rpc("getLatestBlockhash", [{"commitment": "finalized"}])
    blockhash = Hash.from_string(blockhash_res["value"]["blockhash"])
    msg = Message.new_with_blockhash([ix], kp.pubkey(), blockhash)
    tx = Transaction.new_unsigned(msg)
    tx.sign([kp], blockhash)
    b64 = base64.b64encode(bytes(tx)).decode()

    try:
        sig = rpc("sendTransaction", [b64, {"encoding": "base64",
                                             "skipPreflight": False,
                                             "maxRetries": 3}])
    except Exception as e:
        print(f"\n❌ Send failed: {e}")
        return

    print(f"\n✅ Sent. txid: {sig}")
    print(f"Confirm on-chain: https://solscan.io/tx/{sig}")


def cmd_livebuy(args):
    """ONE real buy with real SOL. Gated behind --yes-live. Screens first,
    enforces the hard cap, signs, sends, prints the on-chain txid."""
    from .helius import Helius
    from .wallet import load, pubkey
    from .executor import Executor, ExecConfig
    pk = pubkey()
    if pk is None:
        print("No wallet found. Create one first: wallet-new")
        return
    if not args.yes_live:
        print("⚠️  This spends REAL SOL from your bot wallet:")
        print(f"     {pk}")
        print(f"     {args.size_sol} SOL of {args.symbol} (hard cap {args.max_sol}).")
        print("     Re-run with --yes-live to actually send it.")
        return
    kp = load()
    ex = Executor(helius=Helius(), keypair=kp,
                  cfg=ExecConfig(dry_run=False, max_trade_sol=args.max_sol))
    print(f"LIVE buy: {args.size_sol} SOL of {args.symbol} from {pk[:8]}… "
          f"(screening first)…")
    r = ex.buy(args.mint, args.symbol, args.size_sol)
    print(json.dumps(r, indent=2, default=str))
    if r.get("txid"):
        print(f"\n✅ Sent. Confirm on-chain: https://solscan.io/tx/{r['txid']}")
    elif r.get("status") == "refused":
        print("\nRefused by the safety screen — nothing sent (this is the filter working).")
    else:
        print("\nNo txid returned — check the status/reason above.")


def cmd_livesell(args):
    """Sell a held token back to SOL. Gated behind --yes-live. Reads your actual
    balance, sells `pct` of it via Jupiter, prints the on-chain txid."""
    from .helius import Helius
    from .wallet import load, pubkey
    from .executor import Executor, ExecConfig
    pk = pubkey()
    if pk is None:
        print("No wallet found. Create one first: wallet-new")
        return
    h = Helius()
    raw, dec = h.token_balance(pk, args.mint)
    if raw <= 0:
        print(f"Wallet holds 0 {args.symbol} ({args.mint[:8]}…). Nothing to sell.")
        return
    ui = raw / (10 ** dec) if dec else raw
    sell_raw = int(raw * args.pct / 100)
    print(f"Holdings: {ui:,.4f} {args.symbol}. Selling {args.pct}% = "
          f"{sell_raw/(10**dec):,.4f} {args.symbol} back to SOL.")
    if not args.yes_live:
        print("Re-run with --yes-live to actually send the sell.")
        return
    kp = load()
    ex = Executor(helius=h, keypair=kp, cfg=ExecConfig(dry_run=False))
    r = ex.sell(args.mint, args.symbol, sell_raw)
    print(json.dumps(r, indent=2, default=str))
    if r.get("txid"):
        print(f"\n✅ Sold. Confirm on-chain: https://solscan.io/tx/{r['txid']}")
    else:
        print("\nNo txid — check status/reason above.")


def cmd_breaker_status(args):
    """Show the circuit breaker state, or reset it (clears halt + daily counters)."""
    from .circuit_breaker import CircuitBreaker
    b = CircuitBreaker()
    if args.reset:
        b.reset()
        print("Circuit breaker reset.\n")
    print(b.status())


def cmd_dashboard(args):
    """Serve the live dashboard over wifi. Open your Mac's IP on your phone."""
    from .dashboard import serve, _lan_ip
    wallet = args.wallet
    helius = None
    if wallet is None:
        try:
            from .wallet import pubkey
            wallet = pubkey()
        except Exception:
            wallet = None
    if wallet:
        try:
            from .helius import Helius
            helius = Helius()
        except Exception:
            helius = None
    ip = _lan_ip()
    print("=" * 56)
    print("  FOMO ALPHA dashboard is live.")
    print(f"  On this Mac:     http://localhost:{args.port}")
    print(f"  On your iPhone:  http://{ip}:{args.port}   (same wifi)")
    print("  In Safari: Share -> Add to Home Screen for the app feel.")
    print("  Ctrl+C to stop.")
    print("=" * 56)
    try:
        serve(host="0.0.0.0", port=args.port, wallet=wallet, helius=helius)
    except KeyboardInterrupt:
        print("\nDashboard stopped.")


def main():
    p = argparse.ArgumentParser(prog="fomo_alpha")
    sub = p.add_subparsers()
    wn = sub.add_parser("wallet-new", help="create a fresh Solana wallet you control")
    wn.add_argument("--overwrite", action="store_true", help="DANGER: replace existing wallet")
    wn.set_defaults(fn=cmd_wallet_new)
    wi = sub.add_parser("wallet-info", help="show your wallet's public key")
    wi.set_defaults(fn=cmd_wallet_info)
    db = sub.add_parser("dry-buy", help="dry-run a buy on a real mint (screens+quotes, no spend)")
    db.add_argument("mint")
    db.add_argument("symbol")
    db.add_argument("--sol", type=float, default=0.02, help="SOL size to simulate")
    db.add_argument("--max-sol", dest="max_sol", type=float, default=0.05, help="hard cap")
    db.set_defaults(fn=cmd_drybuy)
    cp = sub.add_parser("copy", help="pull a user's swaps -> dry-run copy the Solana buys")
    cp.add_argument("user_id", help="Fomo user UUID (from a /swaps or /balances URL)")
    cp.add_argument("--size-sol", dest="size_sol", type=float, default=0.02, help="SOL per copied buy")
    cp.add_argument("--max-sol", dest="max_sol", type=float, default=0.05, help="hard cap")
    cp.add_argument("--min-usd", dest="min_usd", type=float, default=0.0, help="ignore trades smaller than this USD")
    cp.set_defaults(fn=cmd_copy)
    bp = sub.add_parser("be-probe", help="dump real Birdeye response shapes (run once)")
    bp.add_argument("--mint", default=None, help="optional token to probe top-traders on")
    bp.set_defaults(fn=cmd_be_probe)
    sm = sub.add_parser("smartmoney", help="discover smart-money wallets on-chain")
    sm.add_argument("--tokens", type=int, default=15, help="trending tokens to scan")
    sm.add_argument("--per-token", dest="per_token", type=int, default=10, help="top traders per token")
    sm.add_argument("--time-frame", dest="time_frame", default="24h", help="24h/1w etc")
    sm.add_argument("--top", type=int, default=15, help="how many to print")
    sm.add_argument("--veterans", action="store_true", help="check track records, flag 14+ day veterans")
    sm.add_argument("--min-days", dest="min_days", type=int, default=14, help="veteran threshold in active days")
    sm.set_defaults(fn=cmd_smartmoney)
    ins = sub.add_parser("inspect", help="assess a wallet's history: skill vs luck")
    ins.add_argument("address", help="wallet address to inspect")
    ins.add_argument("--max-tx", dest="max_tx", type=int, default=100, help="swaps to pull")
    ins.set_defaults(fn=cmd_inspect)
    wt = sub.add_parser("watch", help="watch one or more wallets' buys, dry-run copy them")
    wt.add_argument("addresses", nargs="+",
                     help="wallet(s) to watch (e.g. validated veterans); pass 2+ to "
                          "mirror multiple wallets in one process with ONE shared "
                          "circuit breaker (combined cap, not per-wallet)")
    wt.add_argument("--replay", type=int, default=3, help="process last N historical buys on start")
    wt.add_argument("--once", action="store_true", help="replay + baseline, no live loop")
    wt.add_argument("--interval", type=int, default=20, help="poll seconds")
    wt.add_argument("--size-sol", dest="size_sol", type=float, default=0.02, help="SOL per copied buy")
    wt.add_argument("--max-sol", dest="max_sol", type=float, default=0.05, help="hard cap")
    wt.add_argument("--daily-cap", dest="daily_cap", type=float, default=0.10,
                     help="max SOL deployable per day, shared across ALL watched wallets")
    wt.add_argument("--max-positions", dest="max_positions", type=int, default=3, help="max open positions")
    wt.add_argument("--max-trades", dest="max_trades", type=int, default=10, help="max trades per day")
    wt.add_argument("--stop-loss", dest="stop_loss", type=float, default=0.35, help="exit a position down this fraction, e.g. 0.35 for 35 percent")
    wt.add_argument("--live", action="store_true", help="TRADE REAL SOL (needs --yes-live)")
    wt.add_argument("--yes-live", dest="yes_live", action="store_true", help="REQUIRED with --live to actually spend")
    wt.set_defaults(fn=cmd_watch)
    bs = sub.add_parser("breaker-status", help="show or reset the circuit breaker")
    bs.add_argument("--reset", action="store_true", help="clear halt + daily counters")
    bs.set_defaults(fn=cmd_breaker_status)
    dsh = sub.add_parser("dashboard", help="serve a live dashboard to your phone over wifi")
    dsh.add_argument("--port", type=int, default=8787, help="port to serve on")
    dsh.add_argument("--wallet", default=None, help="wallet to show balance for (default: bot wallet)")
    dsh.set_defaults(fn=cmd_dashboard)
    sct = sub.add_parser("scalp-trade", help="one fast entry + fixed take-profit/stop-loss/time-limit exit (gated --yes-live)")
    sct.add_argument("mint", help="token mint to buy")
    sct.add_argument("symbol", help="label for the token")
    sct.add_argument("--sol", type=float, required=True, help="SOL to spend on entry")
    sct.add_argument("--max-sol", dest="max_sol", type=float, default=0.15, help="hard cap (safety clamp)")
    sct.add_argument("--take-profit", dest="take_profit", type=float, default=0.40, help="sell 100%% at this gain fraction, e.g. 0.40 = +40%%")
    sct.add_argument("--stop-loss", dest="stop_loss", type=float, default=0.20, help="sell 100%% at this loss fraction, e.g. 0.20 = -20%%")
    sct.add_argument("--max-seconds", dest="max_seconds", type=int, default=600, help="hard time limit - force-exit regardless of price")
    sct.add_argument("--interval", type=int, default=20, help="poll seconds")
    sct.add_argument("--slippage-bps", dest="slippage_bps", type=int, default=150, help="max slippage, basis points")
    sct.add_argument("--state-file", dest="state_file", default="fomo_scalp_state.json", help="where to persist position state")
    sct.add_argument("--yes-live", dest="yes_live", action="store_true", help="REQUIRED to actually spend")
    sct.set_defaults(fn=cmd_scalptrade)
    wf = sub.add_parser("whatif", help="hindsight-only: replay the tiered-exit rule against real price history for tokens we didn't buy")
    wf.add_argument("--token", action="append", default=[], required=True, help="SYMBOL:MINT, repeatable")
    wf.add_argument("--since", default=None, help="ISO entry timestamp (default: read from --state-file)")
    wf.add_argument("--state-file", dest="state_file", default="fomo_spec_state.json", help="fall back to this position's started_ts if --since omitted")
    wf.add_argument("--sol", type=float, default=0.20, help="hypothetical entry size")
    wf.add_argument("--tier1-gain", dest="tier1_gain", type=float, default=0.5)
    wf.add_argument("--tier1-frac", dest="tier1_frac", type=float, default=0.5)
    wf.add_argument("--trail-dd", dest="trail_dd", type=float, default=0.25)
    wf.add_argument("--stop-loss", dest="stop_loss", type=float, default=0.35)
    wf.set_defaults(fn=cmd_whatif)
    st = sub.add_parser("spec-trade", help="one speculative entry + automated tiered exit (gated --yes-live)")
    st.add_argument("mint", help="token mint to buy")
    st.add_argument("symbol", help="label for the token")
    st.add_argument("--sol", type=float, default=None, help="SOL to spend on entry (required unless --resume)")
    st.add_argument("--max-sol", dest="max_sol", type=float, default=0.25, help="hard cap (safety clamp, not a target)")
    st.add_argument("--tier1-gain", dest="tier1_gain", type=float, default=0.5, help="take partial profit once up this fraction, e.g. 0.5 = +50%%")
    st.add_argument("--tier1-frac", dest="tier1_frac", type=float, default=0.5, help="fraction of the position to sell at tier1")
    st.add_argument("--trail-dd", dest="trail_dd", type=float, default=0.25, help="after tier1, exit the rest if it drops this fraction from its peak")
    st.add_argument("--stop-loss", dest="stop_loss", type=float, default=0.35, help="hard exit if value drops this fraction below cost basis, active throughout")
    st.add_argument("--interval", type=int, default=25, help="poll seconds")
    st.add_argument("--slippage-bps", dest="slippage_bps", type=int, default=150, help="max slippage, basis points")
    st.add_argument("--state-file", dest="state_file", default="fomo_spec_state.json", help="where to persist position state")
    st.add_argument("--resume", action="store_true", help="don't buy - resume monitoring an existing open position from --state-file (rule/holding come from the saved state, not these flags)")
    st.add_argument("--yes-live", dest="yes_live", action="store_true", help="REQUIRED to actually spend")
    st.set_defaults(fn=cmd_spectrade)
    ss = sub.add_parser("send-sol", help="send native SOL from the bot wallet elsewhere (gated --yes-live)")
    ss.add_argument("destination", help="destination Solana address")
    ss.add_argument("--amount", type=float, default=None, help="SOL to send (default: entire balance minus network fee)")
    ss.add_argument("--yes-live", dest="yes_live", action="store_true", help="REQUIRED to actually send")
    ss.set_defaults(fn=cmd_sendsol)
    lb = sub.add_parser("livebuy", help="ONE real buy (gated behind --yes-live)")
    lb.add_argument("mint", help="token mint to buy")
    lb.add_argument("symbol", help="label for the token")
    lb.add_argument("--size-sol", dest="size_sol", type=float, default=0.005, help="SOL to spend (keep tiny)")
    lb.add_argument("--max-sol", dest="max_sol", type=float, default=0.01, help="hard cap")
    lb.add_argument("--yes-live", dest="yes_live", action="store_true", help="REQUIRED to actually spend")
    lb.set_defaults(fn=cmd_livebuy)
    ls = sub.add_parser("livesell", help="sell a held token back to SOL (gated --yes-live)")
    ls.add_argument("mint", help="token mint to sell")
    ls.add_argument("symbol", help="label for the token")
    ls.add_argument("--pct", type=float, default=100, help="percent of holdings to sell")
    ls.add_argument("--yes-live", dest="yes_live", action="store_true", help="REQUIRED to actually sell")
    ls.set_defaults(fn=cmd_livesell)
    s = sub.add_parser("score", help="score a trader from a JSON of stats")
    s.add_argument("file")
    s.set_defaults(fn=cmd_score)
    f = sub.add_parser("fingerprint", help="resolve on-chain address from positions w/ mints")
    f.add_argument("file")
    f.set_defaults(fn=cmd_fingerprint)
    rr = sub.add_parser("resolve", help="ticker/name -> Solana mint")
    rr.add_argument("symbol")
    rr.add_argument("name", nargs="?", default=None)
    rr.set_defaults(fn=cmd_resolve)
    idf = sub.add_parser("identify", help="Fomo positions -> mints -> on-chain wallet")
    idf.add_argument("file")
    idf.set_defaults(fn=cmd_identify)
    sc = sub.add_parser("screen", help="honeypot/rug filter for a mint")
    sc.add_argument("mint")
    sc.set_defaults(fn=cmd_screen)
    a = p.parse_args()
    if not hasattr(a, "fn"):
        p.print_help()
        sys.exit(1)
    a.fn(a)


if __name__ == "__main__":
    main()
