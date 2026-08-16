"""Pull the REAL discovery endpoints out of your Fomo HAR capture.

We know the leaderboard/balance endpoints exist, but wiring a client needs the
exact method, auth, and JSON shape. Guessing wastes time. This reads the actual
recorded request+response so we map it right the first time.

Usage:
    python3 -m fomo_alpha.har_discovery ~/Downloads/fomo.family.har

For each discovery-ish call it prints: method, URL, whether an auth header was
present (value redacted), and the response's JSON structure. It also saves each
full response to fomo_sample_<name>.json so we can map fields exactly.
"""
import json
import sys
import re

# endpoints that carry trader / holder / balance data
INTERESTING = ("hodlers", "leaderboard", "/balances", "/users/", "feed")


def _auth_present(headers):
    for h in headers:
        if h.get("name", "").lower() in ("authorization", "x-auth-token", "cookie"):
            v = h.get("value", "")
            return f"YES ({h['name']}: {v[:6]}…{len(v)} chars)"
    return "no"


def _shape(obj, depth=0, max_depth=2):
    """Describe JSON structure without dumping huge values."""
    pad = "  " * depth
    if isinstance(obj, dict):
        keys = list(obj.keys())
        out = f"dict[{len(keys)} keys]: {', '.join(keys[:12])}"
        if depth < max_depth and keys:
            # expand the first list-valued key (likely the rows)
            for k in keys:
                if isinstance(obj[k], list) and obj[k]:
                    out += f"\n{pad}  '{k}' -> " + _shape(obj[k], depth + 1, max_depth)
                    break
        return out
    if isinstance(obj, list):
        head = obj[0] if obj else None
        return f"list[{len(obj)}] of " + _shape(head, depth + 1, max_depth)
    return type(obj).__name__


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "fomo.family.har"
    har = json.load(open(path))
    entries = har["log"]["entries"]
    n_shown = 0
    seen = set()
    for e in entries:
        url = e["request"]["url"]
        low = url.lower()
        if not any(tok in low for tok in INTERESTING):
            continue
        base = url.split("?")[0]
        method = e["request"]["method"]
        key = (method, base)
        if key in seen:
            continue
        seen.add(key)

        print("=" * 66)
        print(f"{method}  {base}")
        print(f"auth header: {_auth_present(e['request'].get('headers', []))}")
        # request body (for POST filter payloads)
        pd = (e["request"].get("postData") or {}).get("text", "")
        if pd:
            print(f"request body: {pd[:200]}")
        # response
        rt = (e["response"].get("content") or {}).get("text", "") or ""
        try:
            data = json.loads(rt)
        except Exception:
            print(f"response: non-JSON or empty ({len(rt)} bytes)")
            continue
        print("response shape:")
        print("  " + _shape(data))
        # save full sample for field mapping
        name = re.sub(r"[^a-z0-9]+", "_", base.lower()).strip("_")[-40:]
        fn = f"fomo_sample_{name}.json"
        with open(fn, "w") as f:
            json.dump(data, f, indent=2)
        print(f"full sample saved -> {fn}")
        n_shown += 1

    print("=" * 66)
    if n_shown == 0:
        print("No discovery endpoints found in this HAR. Was the leaderboard on "
              "screen during capture? A fresh capture while viewing it will catch them.")
    else:
        print(f"Found {n_shown} discovery endpoint(s). Open the fomo_sample_*.json "
              f"files (or paste the shapes here) and we map them to Trader.")


if __name__ == "__main__":
    main()
