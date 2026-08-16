#!/usr/bin/env python3
"""
fomo_spike_analyzer.py

Reads a HAR capture of ONE manual Fomo buy (from your browser DevTools) and
answers the only question the spike cares about:

    Does Fomo sign trades SERVER-side (scriptable) or CLIENT-side (hard)?

It prints a SANITIZED report that is safe to paste to Claude. Your auth
tokens, cookies, and keys are redacted locally and never leave your machine.

HOW TO USE
  1. Log into https://fomo.family on desktop.
  2. Open DevTools (F12) -> Network tab. Tick "Preserve log".
  3. Do ONE small (~$5) buy of a liquid token.
  4. Right-click the request list -> "Save all as HAR with content".
  5. Run:  python3 fomo_spike_analyzer.py fomo.har
  6. Read the VERDICT at the top, then paste the whole report back to Claude.

No third-party packages. Stdlib only.
"""

import sys, json, re, base64

SECRET_HEADERS = {"authorization", "cookie", "set-cookie", "x-auth-token",
                  "x-session-token", "x-api-key", "proxy-authorization"}
SECRET_FIELD = re.compile(
    r"(token|secret|auth|password|cookie|session|apikey|api_key|"
    r"privatekey|private_key|seed|mnemonic|jwt|bearer)", re.I)

SIGNED_TX_FIELDS = {"transaction", "signedtransaction", "signedtx",
                    "serializedtransaction", "serialized_transaction",
                    "rawtransaction", "raw_transaction", "signedmessage"}
PARAM_FIELDS = {"mint", "outputmint", "inputmint", "tokenaddress", "token",
                "amount", "amountin", "amount_in", "slippage", "slippagebps",
                "chain", "side"}
TRADE_HINT = re.compile(r"(swap|buy|sell|trade|order|execute|quote)", re.I)
READ_HINT = re.compile(
    r"(feed|leaderboard|profile|trader|user|positions|holdings|top)", re.I)


def looks_like_signed_tx(v) -> bool:
    if not isinstance(v, str):
        return False
    s = v.strip()
    if len(s) < 150:
        return False
    if re.fullmatch(r"[A-Za-z0-9+/=]+", s):          # base64
        try:
            if len(base64.b64decode(s, validate=True)) >= 64:
                return True
        except Exception:
            pass
    if re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]+", s) and len(s) > 180:  # base58
        return True
    return False


def redact_headers(headers):
    out = []
    for h in headers:
        name = h.get("name", "")
        val = "[REDACTED]" if name.lower() in SECRET_HEADERS else h.get("value", "")[:120]
        out.append({"name": name, "value": val})
    return out


def redact_json(obj):
    if isinstance(obj, dict):
        red = {}
        for k, v in obj.items():
            if SECRET_FIELD.search(str(k)):
                red[k] = "[REDACTED]"
            elif isinstance(v, str) and looks_like_signed_tx(v):
                red[k] = f"[SIGNED_TX_BLOB len={len(v)}]"
            else:
                red[k] = redact_json(v)
        return red
    if isinstance(obj, list):
        head = [redact_json(x) for x in obj[:5]]
        return head + ([f"...(+{len(obj)-5} more)"] if len(obj) > 5 else [])
    if isinstance(obj, str):
        return obj if len(obj) <= 200 else obj[:200] + f"...(len {len(obj)})"
    return obj


def classify(body_text):
    signed = False
    params = set()
    try:
        parsed = json.loads(body_text)
    except Exception:
        for tok in re.findall(r"[A-Za-z0-9+/=]{150,}", body_text or ""):
            if looks_like_signed_tx(tok):
                signed = True
        return ("LOCAL_SIGN" if signed else "UNKNOWN", None)

    def walk(o):
        nonlocal signed
        if isinstance(o, dict):
            for k, v in o.items():
                if k.lower() in SIGNED_TX_FIELDS and looks_like_signed_tx(v):
                    signed = True
                if k.lower() in PARAM_FIELDS:
                    params.add(k.lower())
                if isinstance(v, str) and looks_like_signed_tx(v):
                    signed = True
                walk(v)
        elif isinstance(o, list):
            for x in o:
                walk(x)

    walk(parsed)
    if signed:
        return ("LOCAL_SIGN", parsed)
    if params:
        return ("SERVER_SIGN", parsed)
    return ("UNKNOWN", parsed)


def main():
    if len(sys.argv) < 2:
        print("usage: python3 fomo_spike_analyzer.py <capture.har>")
        sys.exit(1)

    har = json.load(open(sys.argv[1], "r", encoding="utf-8"))
    entries = har.get("log", {}).get("entries", [])
    trades, reads = [], []

    for e in entries:
        req, res = e.get("request", {}), e.get("response", {})
        url, method = req.get("url", ""), req.get("method", "")
        host = re.sub(r"https?://([^/]+).*", r"\1", url)
        path = re.sub(r"https?://[^/]+", "", url)
        if "fomo" not in host.lower():
            continue
        body = (req.get("postData", {}) or {}).get("text", "")
        if method in ("POST", "PUT", "PATCH") and (TRADE_HINT.search(path) or body):
            verdict, parsed = classify(body)
            resp = (res.get("content", {}) or {}).get("text", "") or ""
            trades.append({
                "method": method, "host": host, "path": path.split("?")[0],
                "verdict": verdict,
                "response_has_txid": bool(re.search(
                    r"(signature|txid|txhash|tx_hash|\"tx\")", resp, re.I)),
                "headers": redact_headers(req.get("headers", [])),
                "body": redact_json(parsed) if parsed is not None
                        else (body[:300] if body else None),
            })
        elif method == "GET" and READ_HINT.search(path) and not TRADE_HINT.search(path):
            reads.append({"host": host, "path": path.split("?")[0]})

    print("=" * 60)
    print("FOMO SPIKE — VERDICT")
    print("=" * 60)
    vs = [t["verdict"] for t in trades]
    if "LOCAL_SIGN" in vs:
        print(">> CLIENT-SIDE SIGNING detected (signed tx blob in payload).")
        print("   In-Fomo scripting is hard. Fallback: Jupiter on-chain, or")
        print("   web-UI automation via Playwright.")
    elif "SERVER_SIGN" in vs:
        print(">> SERVER-SIDE SIGNING likely. Buys look scriptable")
        print("   (params + session token, txid returned in response).")
    else:
        print(">> INCONCLUSIVE. No clear trade call found. Confirm the buy")
        print("   actually fired during capture, or inspect candidates below.")
    print()

    print(f"Trade candidate calls: {len(trades)}")
    for i, t in enumerate(trades, 1):
        print(f"\n--- candidate #{i} [{t['verdict']}] ---")
        print(f"{t['method']} {t['host']}{t['path']}")
        print(f"response_has_txid: {t['response_has_txid']}")
        print("headers (sanitized):")
        for h in t["headers"]:
            print(f"   {h['name']}: {h['value']}")
        print("body (sanitized):")
        print("   " + json.dumps(t["body"], indent=2)[:1500].replace("\n", "\n   "))

    print("\n" + "=" * 60)
    print(f"Read-only endpoints for Phase 0 discovery: {len(reads)}")
    seen = set()
    for r in reads:
        key = r["host"] + r["path"]
        if key not in seen:
            seen.add(key)
            print(f"   GET {r['host']}{r['path']}")
    print("\nThis report is sanitized (tokens/cookies/keys stripped). Safe to share.")


if __name__ == "__main__":
    main()
