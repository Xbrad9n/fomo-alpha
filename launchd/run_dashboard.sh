#!/bin/bash
cd ~/projects/fomo-alpha
export HELIUS_API_KEY=$(cat ~/.helius_key | tr -d '[:space:]')
exec /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -u -m fomo_alpha.run dashboard --port 8787
