import os

# ---------------- Helius (set HELIUS_API_KEY once you sign up) ----------------
HELIUS_API_KEY = os.environ.get("HELIUS_API_KEY", "")
HELIUS_API = "https://api.helius.xyz/v0"          # webhooks + enhanced tx
# RPC url is built per-client from the key.

# ---------------- Fomo read-only endpoints -----------------------------------
# Base + paths observed in the HAR spike. har_discovery.py confirms exact method,
# auth, and JSON shape from your capture; adjust paths here if it shows otherwise.
FOMO_API_BASE          = "https://prod-api.fomo.family"  # confirmed in spike
FOMO_LEADERBOARD_PATH  = "/hodlers/top"                  # leaderboard (also /hodlers/friends)
FOMO_PROFILE_PATH      = "/v2/users/{handle}/balances"   # user positions (may expose wallet)
FOMO_FEED_PATH         = "/feed/token"                   # activity feed

# The analyzer shows the auth header NAME (often 'authorization'). Supply the
# VALUE at runtime via env so it never sits in source.
FOMO_AUTH_HEADER  = os.environ.get("FOMO_AUTH_HEADER", "authorization")
FOMO_SESSION_TOKEN = os.environ.get("FOMO_SESSION_TOKEN", "")

# ---------------- Scoring weights (you chose: weight all) ---------------------
# Tune freely. early_entry is 0 until the on-chain layer fills it.
WEIGHTS = {
    "pnl":             0.30,
    "consistency":     0.30,
    "early_entry":     0.20,
    "hold_discipline": 0.10,
    "activity":        0.10,
}
