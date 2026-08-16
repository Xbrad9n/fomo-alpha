"""List POST endpoints in a HAR, grouped, with body sizes — to find the real trade call.

Usage: python3 fomo_alpha/har_endpoints.py fomo.family.har
"""
import json
import sys
from collections import defaultdict

# obvious telemetry/analytics hosts+paths we can ignore
NOISE = ("datadoghq", "datadog", "/i/v0/e", "iterable", "segment", "sentry",
         "google-analytics", "googletagmanager", "mixpanel", "amplitude",
         "/rum", "browser-intake", "fullstory", "hotjar", "intercom")


def is_noise(url):
    u = url.lower()
    return any(n in u for n in NOISE)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "fomo.family.har"
    har = json.load(open(path))
    groups = defaultdict(lambda: {"n": 0, "sizes": [], "has_txid": 0})
    for e in har["log"]["entries"]:
        req = e["request"]
        if req["method"] != "POST":
            continue
        url = req["url"].split("?")[0]
        key = url
        g = groups[key]
        g["n"] += 1
        body = (req.get("postData") or {}).get("text", "") or ""
        g["sizes"].append(len(body))
        resp_text = (e["response"].get("content") or {}).get("text", "") or ""
        if any(k in resp_text for k in ("txid", "signature", "txHash", "hash")):
            g["has_txid"] += 1

    signal = {k: v for k, v in groups.items() if not is_noise(k)}
    noise = {k: v for k, v in groups.items() if is_noise(k)}

    print("=" * 60)
    print("SIGNAL — non-telemetry POST endpoints (the trade is likely here)")
    print("=" * 60)
    for url, v in sorted(signal.items(), key=lambda x: -x[1]["n"]):
        avg = sum(v["sizes"]) // max(len(v["sizes"]), 1)
        flag = "  <-- response mentions txid/hash!" if v["has_txid"] else ""
        print(f"{v['n']:>3}x  avg_body={avg:>5}B  {url}{flag}")

    print()
    print(f"(filtered out {sum(v['n'] for v in noise.values())} telemetry calls "
          f"across {len(noise)} endpoints)")


if __name__ == "__main__":
    main()
