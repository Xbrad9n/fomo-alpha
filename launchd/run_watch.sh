#!/bin/bash
# Hardcoded safe params - this is the one and only place the copy-bot's live
# flags live for the launchd-managed instance. Change here, not in the plist.
cd ~/projects/fomo-alpha
export HELIUS_API_KEY=$(cat ~/.helius_key | tr -d '[:space:]')
export BIRDEYE_API_KEY=$(cat ~/.birdeye_key | tr -d '[:space:]')
exec /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -u -m fomo_alpha.run watch \
  6V3gqufjXTBXo9jT9w2BZ5M3LzWRBn7yCqJHiKtKoABc \
  42hbDRoqGGkwZLCzt6pAj6QmcPQ2LAW4sUoYBgRXeHkx \
  --live --yes-live \
  --daily-cap 0.12 --size-sol 0.02 --max-positions 3 --stop-loss 0.35 --interval 120
