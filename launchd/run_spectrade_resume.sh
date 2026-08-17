#!/bin/bash
# CRITICAL: --resume only, ever. This must never be able to trigger a fresh
# buy on its own - it only continues monitoring a position a human already
# opened by hand. If fomo_spec_state.json shows no open position (or doesn't
# exist), spec-trade --resume just prints a message and exits 0 - launchd's
# SuccessfulExit:false in the plist means it will NOT be relaunched in that
# case, so this sits idle rather than looping.
cd ~/projects/fomo-alpha
export HELIUS_API_KEY=$(cat ~/.helius_key | tr -d '[:space:]')
export BIRDEYE_API_KEY=$(cat ~/.birdeye_key | tr -d '[:space:]')
exec /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -u -m fomo_alpha.run spec-trade \
  4nswj3o1Lo9iWYvvRJxUD8vbCy9ay7QQoXYcncHNbonk SPSC \
  --resume --yes-live
