"""Turn Fomo /swaps records into copy signals — scoped to what we can execute.

The big lesson from the swap capture: Fomo trades are heavily CROSS-CHAIN. A
single swap can spend Solana USDC to buy an EVM token via a relay. Our executor
is Jupiter/Solana-only, so we must filter to Solana-actionable trades before
acting. This module does that filtering explicitly and logs why anything is
skipped, so nothing fails silently.

parse_swap(swap)      -> ParsedSwap (direction, token, chain, usd, actionable)
signals_from_response -> [Signal] for Solana buys only (what the executor can do)
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from .models import Signal

SOLANA_NET = 1399811149

# "cash" legs — spending these = a BUY; receiving these = a SELL
USDC_SOL = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT_SOL = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
WSOL     = "So11111111111111111111111111111111111111112"
SOL_NATIVE = "So11111111111111111111111111111111111111111"
CASH = {USDC_SOL, USDT_SOL, WSOL, SOL_NATIVE}


def _is_solana_addr(addr):
    """Solana mints are base58 (no 0x prefix); EVM tokens start with 0x."""
    return bool(addr) and not addr.lower().startswith("0x")


def _ts(iso):
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())
    except Exception:
        return 0


@dataclass
class ParsedSwap:
    action: str              # "buy" | "sell" | "other"
    token_address: str       # the non-cash token (what was bought/sold)
    token_network: Optional[int]
    usd: float
    ts: int
    wallet: str
    source_tx: str
    actionable: bool         # True only if our Solana executor could copy it
    reason: str              # why actionable / why not


def parse_swap(swap):
    in_addr = swap.get("inTokenAddress", "")
    out_addr = swap.get("outTokenAddress", "")
    in_net = swap.get("inNetworkId")
    out_net = swap.get("outNetworkId")
    usd = float(swap.get("humanUsdAmountIn") or swap.get("humanUsdAmountOut") or 0)
    ts = _ts(swap.get("createdAt", ""))
    wallet = swap.get("address", "")
    tx = swap.get("signature", "")

    in_cash = in_addr in CASH
    out_cash = out_addr in CASH

    if in_cash and not out_cash:
        action, token, net = "buy", out_addr, out_net
    elif out_cash and not in_cash:
        action, token, net = "sell", in_addr, in_net
    elif not in_cash and not out_cash:
        # token->token; treat the received side as the position of interest
        action, token, net = "buy", out_addr, out_net
    else:
        # cash->cash (stable rotation) — not a trade we copy
        return ParsedSwap("other", "", None, usd, ts, wallet, tx, False,
                          "cash-to-cash, not a copyable trade")

    # scope filter: can our Solana/Jupiter executor actually do this?
    if net == SOLANA_NET and _is_solana_addr(token):
        actionable = True
        reason = "Solana token — executable via Jupiter"
    else:
        actionable = False
        net_label = "Solana" if net == SOLANA_NET else f"network {net}"
        kind = "EVM 0x address" if not _is_solana_addr(token) else net_label
        reason = f"out of scope — token on {net_label} ({kind}); executor is Solana-only"

    return ParsedSwap(action, token, net, usd, ts, wallet, tx, actionable, reason)


def signals_from_response(swaps_response, action_filter="buy", min_usd=0.0):
    """Extract executor-ready Signals (Solana, actionable) from a /swaps payload.

    Returns (signals, skipped) where skipped is a list of (ParsedSwap) we could
    not act on — kept so you can see coverage, not silently dropped.
    """
    ro = swaps_response.get("responseObject", swaps_response)
    rows = ro.get("swaps", []) if isinstance(ro, dict) else (ro or [])
    signals, skipped = [], []
    for sw in rows:
        p = parse_swap(sw)
        if p.action == "other":
            skipped.append(p)
            continue
        if action_filter and p.action != action_filter:
            continue
        if not p.actionable or p.usd < min_usd:
            skipped.append(p)
            continue
        signals.append(Signal(wallet=p.wallet, action=p.action, mint=p.token_address,
                              symbol="", amount=p.usd, ts=p.ts, source_tx=p.source_tx))
    return signals, skipped
