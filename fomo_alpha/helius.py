"""Thin Helius wrapper: RPC reads, token-holder lookup, webhooks, enhanced tx.

Set HELIUS_API_KEY in your environment (free tier is fine to start).
"""
import requests
from .config import HELIUS_API, HELIUS_API_KEY


class Helius:
    def __init__(self, api_key=None):
        self.key = api_key or HELIUS_API_KEY
        if not self.key:
            raise RuntimeError("Set HELIUS_API_KEY (env) before using Helius.")
        self.rpc_url = f"https://mainnet.helius-rpc.com/?api-key={self.key}"

    # ---- generic JSON-RPC ----
    def rpc(self, method, params):
        r = requests.post(self.rpc_url,
                          json={"jsonrpc": "2.0", "id": "1",
                                "method": method, "params": params},
                          timeout=30)
        r.raise_for_status()
        return r.json().get("result")

    def token_decimals(self, mint):
        res = self.rpc("getTokenSupply", [mint])
        try:
            return int(res["value"]["decimals"])
        except Exception:
            return 0

    def token_holders(self, mint, limit=1000, max_pages=50):
        """(owner, raw_amount) for a mint via Helius getTokenAccounts (paginated)."""
        holders, page = [], 1
        while page <= max_pages:
            res = self.rpc("getTokenAccounts",
                           {"mint": mint, "page": page, "limit": limit})
            accts = (res or {}).get("token_accounts", [])
            if not accts:
                break
            holders.extend((a.get("owner"), a.get("amount", 0)) for a in accts)
            if len(accts) < limit:
                break
            page += 1
        return holders

    # ---- mint / token safety reads ----
    def account_info(self, pubkey):
        """jsonParsed account info. For a mint, .parsed.info has mint/freeze
        authority, supply, decimals; .owner tells SPL vs Token-2022."""
        res = self.rpc("getAccountInfo", [pubkey, {"encoding": "jsonParsed"}])
        return (res or {}).get("value")

    def largest_accounts(self, mint):
        """Top ~20 token accounts for a mint (address, uiAmount)."""
        res = self.rpc("getTokenLargestAccounts", [mint])
        return (res or {}).get("value", [])

    # ---- realtime ----
    def create_webhook(self, addresses, webhook_url, tx_types=None):
        payload = {
            "webhookURL": webhook_url,
            "transactionTypes": tx_types or ["SWAP", "TRANSFER"],
            "accountAddresses": list(addresses),
            "webhookType": "enhanced",
        }
        r = requests.post(f"{HELIUS_API}/webhooks?api-key={self.key}",
                          json=payload, timeout=30)
        r.raise_for_status()
        return r.json()

    def parse_transactions(self, signatures):
        r = requests.post(f"{HELIUS_API}/transactions?api-key={self.key}",
                          json={"transactions": list(signatures)}, timeout=30)
        r.raise_for_status()
        return r.json()

    def address_transactions(self, address, tx_type=None, limit=100, before=None):
        """Enhanced parsed tx history for a wallet. type='SWAP' filters to trades.
        Returns newest-first; page with `before`=last signature."""
        url = f"{HELIUS_API}/addresses/{address}/transactions?api-key={self.key}&limit={limit}"
        if tx_type:
            url += f"&type={tx_type}"
        if before:
            url += f"&before={before}"
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        return r.json()

    def token_balance(self, owner, mint):
        """Raw + UI balance of `mint` held by `owner`. Returns (raw:int, decimals:int)."""
        res = self.rpc("getTokenAccountsByOwner",
                       [owner, {"mint": mint}, {"encoding": "jsonParsed"}])
        raw, dec = 0, 0
        for acc in (res or {}).get("value", []):
            info = acc["account"]["data"]["parsed"]["info"]["tokenAmount"]
            raw += int(info.get("amount", 0))
            dec = int(info.get("decimals", 0))
        return raw, dec
