# FOMO Alpha — Setup / Quick Start

## 1. Install dependencies
```bash
pip3 install -r requirements.txt
```

## 2. Set up API keys (one-time)
Three secrets, each saved to a dotfile in your home folder:

```bash
# Helius (Solana RPC + enhanced tx history) - https://helius.dev
echo "YOUR_HELIUS_KEY" > ~/.helius_key
chmod 600 ~/.helius_key

# Birdeye (token discovery / top traders) - https://bds.birdeye.so
echo "YOUR_BIRDEYE_KEY" > ~/.birdeye_key
chmod 600 ~/.birdeye_key
```

## 3. Load keys every new terminal session
Env vars don't persist across terminal windows. Run this at the start of
every session (or better — add it to `~/.zshrc` / `~/.bash_profile` so it's
automatic, or use a `.env` file with `python-dotenv`):

```bash
export HELIUS_API_KEY=$(cat ~/.helius_key | tr -d '[:space:]')
export BIRDEYE_API_KEY=$(cat ~/.birdeye_key | tr -d '[:space:]')
```

## 4. Create the bot's wallet (one-time)
```bash
python3 -m fomo_alpha.run wallet-new
```
Prints a public key. Fund it with a small amount of SOL from your own wallet
(Phantom, etc.) before any live trading. The secret is saved to
`~/.fomo_wallet.json`, owner-read-only, never printed again.

## 5. Verify everything works (dry-run, spends nothing)
```bash
python3 -m fomo_alpha.run dry-buy DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263 BONK --sol 0.02
```
Expect `"screen": "OK"` and `"status": "would_buy"`.

## 6. Find a wallet worth watching
```bash
python3 -m fomo_alpha.run smartmoney --tokens 5 --per-token 10 --top 10 --veterans
```
Look for `💰 PROFITABLE VET` — a wallet with real age, breadth, AND realized
profit. This is a slow, rate-limited call (Birdeye free tier); be patient.

## 7. Dry-run the mirror on a chosen wallet
```bash
python3 -m fomo_alpha.run watch <WALLET_ADDRESS> --replay 8 --once
```

## 8. Go live (only after the above all look right)
```bash
python3 -m fomo_alpha.run breaker-status --reset      # clear any stale halt
python3 -m fomo_alpha.run watch <WALLET_ADDRESS> \
  --live --yes-live \
  --daily-cap 0.12 --size-sol 0.02 --max-positions 3 --stop-loss 0.35
```
`--live` alone will refuse and print the caps; add `--yes-live` to confirm.
Stay attended for the first run — watch it fire real trades before trusting
it unsupervised.

## 9. Watch it from your phone (optional, separate terminal)
```bash
python3 -m fomo_alpha.run dashboard
```
Prints a LAN URL — open on your phone (same wifi), then Safari → Share →
Add to Home Screen for an app-like icon.

---

## Safety defaults (all overridable via flags)
| Guardrail | Default | Flag |
|---|---|---|
| Per-trade cap | 0.05 SOL | `--max-sol` / `--size-sol` |
| Daily spend cap | 0.10–0.12 SOL | `--daily-cap` |
| Max open positions | 3 | `--max-positions` |
| Max trades/day | 10 | `--max-trades` |
| Stop-loss | 35% | `--stop-loss` |

A tripped breaker halts ALL trading until manually cleared:
```bash
python3 -m fomo_alpha.run breaker-status --reset
```

## Full command reference
Run `python3 -m fomo_alpha.run --help` and `<command> --help` for any
subcommand — every flag is documented inline.
