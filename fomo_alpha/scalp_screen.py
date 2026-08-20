"""Extra pre-buy screens for the scalp strategy, on top of honeypot.screen().

Both of these are honest best-effort heuristics, not the real thing:
  - bundler_coordination_check: our Birdeye tier has no access to exact Jito
    bundle IDs, so this looks for unusual same-second clustering in RECENT
    swap activity as a proxy for active bot/bundler coordination on the
    token right now. Real signal, but not literal same-bundle detection.
  - lp_platform_heuristic: our Birdeye tier has no token_security endpoint
    (403 on the free plan), so real LP-lock/burn verification isn't
    available. This only checks whether the mint follows a known launchpad
    vanity-suffix convention (pump.fun/letsbonk.fun auto-burn LP on
    graduation, a documented platform behavior) - NOT a direct LP check.
    Absence of the pattern means "unverified," not "definitely unlocked."
"""


def bundler_coordination_check(mint, helius, sample=30, cluster_window_s=2, cluster_threshold=4):
    import time
    txns = None
    for attempt in range(3):
        try:
            txns = helius.address_transactions(mint, tx_type="SWAP", limit=sample) or []
            break
        except Exception as e:
            if attempt == 2:
                return {"flag": False, "max_cluster": 0,
                        "detail": f"could not check (API error: {e}) - treat as unverified, not safe"}
            time.sleep(2 + attempt * 2)
    times = sorted(t.get("timestamp") for t in txns if t.get("timestamp"))
    if len(times) < cluster_threshold:
        return {"flag": False, "max_cluster": len(times),
                "detail": "not enough recent swap history to assess"}
    max_cluster = 1
    for i in range(len(times)):
        cnt = sum(1 for t in times if abs(t - times[i]) <= cluster_window_s)
        max_cluster = max(max_cluster, cnt)
    flagged = max_cluster >= cluster_threshold
    return {"flag": flagged, "max_cluster": max_cluster,
            "detail": f"{max_cluster} swaps within {cluster_window_s}s of each other "
                      f"in the last {len(times)} (heuristic, not literal Jito-bundle detection)"}


def lp_platform_heuristic(mint):
    suffix_hints = ("pump", "bonk", "moon")
    recognized = mint.lower().endswith(suffix_hints)
    return {"recognized_launchpad_pattern": recognized,
            "detail": ("mint suffix matches a known launchpad convention "
                       "(these platforms auto-burn LP on graduation)" if recognized
                       else "no recognized launchpad suffix - LP lock/burn status "
                            "could NOT be verified at our API tier; treat as unverified, not safe")}


def scalp_screen(mint, helius):
    """Combines both heuristics into one pass/warn/block verdict."""
    bundler = bundler_coordination_check(mint, helius)
    lp = lp_platform_heuristic(mint)
    if bundler["flag"]:
        verdict = "BLOCK"
    elif not lp["recognized_launchpad_pattern"]:
        verdict = "WARN"
    else:
        verdict = "OK"
    return {"verdict": verdict, "bundler": bundler, "lp_heuristic": lp}
