"""fomo_alpha — Phase 0 discovery engine for the Fomo signal bot.

Pipeline:  scrape (Fomo) -> score (wallets) -> fingerprint (-> on-chain address)
           -> watch (Helius webhooks) -> Signal

The scorer and fingerprinter are fully implemented. fomo_client is an adapter
whose endpoints you fill from your spike (fomo_spike_analyzer output).
"""
__version__ = "0.1.0"
