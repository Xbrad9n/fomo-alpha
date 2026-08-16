"""Minimal Jupiter quote client (no API key) for sellability checks.

If a token can't produce a sell route to SOL, it's very likely a honeypot.
"""
import requests

# Jupiter deprecated quote-api.jup.ag/v6 on 2025-10-01. Current free endpoint is
# lite-api.jup.ag/swap/v1 (no key). If lite-api is ever sunset, move to
# api.jup.ag/swap/v1 with a free key from portal.jup.ag. Paths stay the same.
QUOTE_URL = "https://lite-api.jup.ag/swap/v1/quote"
WSOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"


def sol_price_usd(session=None):
    """Current SOL price in USD via a 1-SOL -> USDC quote. None on failure."""
    ok, q = quote(WSOL, USDC, 1_000_000_000, session=session)
    if not ok:
        return None
    try:
        return int(q["outAmount"]) / 1_000_000  # USDC has 6 decimals
    except Exception:
        return None


def quote(input_mint, output_mint, amount_raw, slippage_bps=100, session=None):
    """Return (ok, data). ok=False means no route / error (can't trade)."""
    sess = session or requests
    try:
        r = sess.get(QUOTE_URL, params={
            "inputMint": input_mint, "outputMint": output_mint,
            "amount": int(amount_raw), "slippageBps": slippage_bps,
        }, timeout=20)
    except Exception as e:
        return False, {"error": str(e)}
    if r.status_code != 200:
        try:
            return False, r.json()
        except Exception:
            return False, {"error": f"HTTP {r.status_code}"}
    data = r.json()
    if not data.get("routePlan") or not data.get("outAmount"):
        return False, data
    return True, data


def can_sell(mint, amount_raw, session=None):
    """Can this token be sold to SOL? Returns (sellable, price_impact_pct, detail)."""
    ok, data = quote(mint, WSOL, amount_raw, session=session)
    if not ok:
        return False, None, data
    try:
        impact = float(data.get("priceImpactPct", 0))
    except Exception:
        impact = None
    return True, impact, {"outAmount": data.get("outAmount")}


# --------------------------------------------------------------------------
# Swap execution (build -> sign -> send). Used by executor.py.
# --------------------------------------------------------------------------
SWAP_URL = "https://lite-api.jup.ag/swap/v1/swap"


def build_swap(quote_response, user_pubkey, priority_lamports=None, session=None):
    """Ask Jupiter to build the swap transaction for a given quote.

    Returns (ok, base64_tx_or_error). The tx is an unsigned VersionedTransaction
    serialized as base64 — executor.py deserializes, signs, and sends it.
    """
    sess = session or requests
    body = {
        "quoteResponse": quote_response,
        "userPublicKey": str(user_pubkey),
        "wrapAndUnwrapSol": True,
        "dynamicComputeUnitLimit": True,
    }
    if priority_lamports is not None:
        body["prioritizationFeeLamports"] = int(priority_lamports)
    try:
        r = sess.post(SWAP_URL, json=body, timeout=25)
    except Exception as e:
        return False, {"error": str(e)}
    if r.status_code != 200:
        try:
            return False, r.json()
        except Exception:
            return False, {"error": f"HTTP {r.status_code}"}
    data = r.json()
    tx = data.get("swapTransaction")
    if not tx:
        return False, data
    return True, tx
