"""Turn Helius enhanced-tx webhook payloads into buy/sell Signals.

Wire the receiver to any tiny webserver (Flask/FastAPI): on POST, call
parse_enhanced_tx(body, tracked_addresses) and act on the Signals.
"""
from .models import Signal


def _amt(tok):
    try:
        rta = tok.get("rawTokenAmount", {})
        return float(rta.get("tokenAmount", 0)) / (10 ** int(rta.get("decimals", 0)))
    except Exception:
        return 0.0


def parse_enhanced_tx(events, tracked):
    """events: list of Helius enhanced tx objects. tracked: set of addresses."""
    tracked = set(tracked)
    signals = []
    for tx in events:
        actor = tx.get("feePayer", "")
        swap = (tx.get("events") or {}).get("swap")
        if not swap or actor not in tracked:
            continue
        sig, ts = tx.get("signature", ""), tx.get("timestamp", 0)
        for t in swap.get("tokenOutputs", []) or []:      # received = bought
            signals.append(Signal(actor, "buy", t.get("mint", ""), "", _amt(t), ts, sig))
        for t in swap.get("tokenInputs", []) or []:       # spent = sold
            signals.append(Signal(actor, "sell", t.get("mint", ""), "", _amt(t), ts, sig))
    return signals


# cash legs — spending these to receive a token = a BUY
_CASH = {
    "So11111111111111111111111111111111111111112",   # WSOL
    "So11111111111111111111111111111111111111111",   # native SOL
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",   # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",   # USDT
}


def buy_signals_from_txns(txns, address):
    """Detect BUY signals from a wallet's enhanced-tx history (polling path).

    A buy = the wallet received a non-cash token AND paid out cash (USDC/USDT/SOL)
    in the same tx. Solana-only by construction (Helius returns Solana txns)."""
    return [s for s in trade_signals_from_txns(txns, address) if s.action == "buy"]


def trade_signals_from_txns(txns, address):
    """Detect BOTH buys and sells for a wallet — the full mirror.

    buy  = received a non-cash token AND paid cash/SOL.
    sell = sent a non-cash token AND received cash/SOL.
    """
    out = []
    for tx in txns:
        sig = tx.get("signature", "")
        ts = tx.get("timestamp", 0)
        transfers = tx.get("tokenTransfers") or []
        natives = tx.get("nativeTransfers") or []
        received = [t for t in transfers
                    if t.get("toUserAccount") == address and t.get("mint") not in _CASH]
        sent = [t for t in transfers
                if t.get("fromUserAccount") == address and t.get("mint") not in _CASH]
        paid_cash = any(t.get("fromUserAccount") == address and t.get("mint") in _CASH
                        for t in transfers)
        got_cash = any(t.get("toUserAccount") == address and t.get("mint") in _CASH
                       for t in transfers)
        paid_sol = any(n.get("fromUserAccount") == address for n in natives)
        got_sol = any(n.get("toUserAccount") == address for n in natives)

        if received and (paid_cash or paid_sol):
            for r in received:
                out.append(Signal(address, "buy", r.get("mint", ""), "",
                                  float(r.get("tokenAmount") or 0), ts, sig))
        elif sent and (got_cash or got_sol):
            for s in sent:
                out.append(Signal(address, "sell", s.get("mint", ""), "",
                                  float(s.get("tokenAmount") or 0), ts, sig))
    return out
