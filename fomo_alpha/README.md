# fomo_alpha — Phase 0 discovery engine

Pipeline: **scrape → score → fingerprint → watch → Signal**

```
scrape (Fomo read-only)  ->  fomo_client.py   [adapter, fill from your spike]
score wallets            ->  scorer.py        [DONE, runs now]
fingerprint -> address   ->  fingerprint.py   [DONE, needs HELIUS_API_KEY]
watch on-chain           ->  helius.py + watcher.py  [DONE, needs key]
```

## Try it now (no keys needed)
```bash
pip install -r requirements.txt
python3 -m fomo_alpha.run score sample_trader.json
```

## Wire up Helius (once you have the key)
```bash
export HELIUS_API_KEY=your_key
# positions = [{"mint": "...", "amount": 1980179.93}, {"mint": "...", "amount": 1879762.85}]
python3 -m fomo_alpha.run fingerprint sample_positions.json
```

## After the spike
`fomo_spike_analyzer.py` prints the real Fomo read-only endpoints from your HAR.
1. Paste base + paths into `config.py` (the `FOMO_*` block).
2. Fix the JSON key names in `fomo_client._to_trader()` to match the real response.
Then `FomoClient().leaderboard()` feeds real traders straight into the scorer.

## Scoring
`scorer.py` weights all your signals (see `config.WEIGHTS`):
pnl, consistency (drawdown + risk-adjusted), early_entry (on-chain), hold
discipline, activity. `early_entry` stays 0 until fingerprinting resolves the
wallet — that's the last ~20% of a trader's score.

## Not built yet (later phases)
- ticker → mint resolution (Dexscreener/Birdeye) to feed fingerprint
- execution layer (waits on your spike result: scripted buy vs Jupiter)
- risk/honeypot filter before any auto-buy

## Honeypot / rug filter
```bash
python3 -m fomo_alpha.run screen <mint>     # needs HELIUS_API_KEY
```
Verdict OK / RISKY / BLOCK. Checks freeze + mint authority, Token-2022 transfer
tax, holder concentration, and a live Jupiter sell-quote (no sell route =
honeypot). Run before any auto-buy. Not foolproof against delayed rugs /
LP-unlock timers — treat OK as "no obvious trap right now."
