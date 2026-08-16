"""Birdeye client — smart-money discovery data (top traders, trending tokens).

Free tier: ~30k compute units/month, plenty for POC discovery runs. Key comes
from the BIRDEYE_API_KEY env var so it never sits in source.

Auth: header X-API-KEY. Solana is selected via x-chain: solana.
Docs: https://docs.birdeye.so/reference
"""
import os
import time
import requests

BASE = "https://public-api.birdeye.so"


class Birdeye:
    def __init__(self, api_key=None, chain="solana", pace=1.2):
        self.key = api_key or os.environ.get("BIRDEYE_API_KEY", "")
        if not self.key:
            raise RuntimeError("Set BIRDEYE_API_KEY (env) before using Birdeye.")
        self.pace = pace   # seconds between successful calls (free-tier friendly)
        self.s = requests.Session()
        self.s.headers.update({
            "X-API-KEY": self.key,
            "x-chain": chain,
            "accept": "application/json",
        })

    def _get(self, path, **params):
        # free tier throttles hard; retry 429 with backoff instead of dying
        for attempt in range(5):
            r = self.s.get(BASE + path, params=params, timeout=30)
            if r.status_code == 401:
                raise RuntimeError("Birdeye 401 — key rejected. Check BIRDEYE_API_KEY.")
            if r.status_code == 429:
                wait = 3 + attempt * 4
                time.sleep(wait)
                continue
            r.raise_for_status()
            time.sleep(self.pace)   # gentle spacing between successful calls
            return r.json()
        raise RuntimeError("Birdeye 429 — still rate-limited after retries. "
                           "Free tier is stingy; try fewer --tokens or wait a bit.")

    def trending_tokens(self, limit=20, offset=0):
        """Recently-hot Solana tokens — candidate pool for smart-money mining."""
        data = self._get("/defi/token_trending", sort_by="rank",
                          sort_type="asc", offset=offset, limit=limit)
        return data

    def top_traders(self, mint, limit=10, offset=0, time_frame="24h"):
        """Top traders of a token — the smart-money primitive.
        Returns raw JSON; onchain_discovery maps the fields."""
        data = self._get("/defi/v2/tokens/top_traders", address=mint,
                         time_frame=time_frame, sort_by="volume",
                         sort_type="desc", offset=offset, limit=limit)
        return data
