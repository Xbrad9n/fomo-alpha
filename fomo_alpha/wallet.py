"""Fresh Solana wallet you control — generate, load, inspect.

The bot signs its OWN Jupiter swaps with this key. It is NEVER Fomo's key and
never leaves your machine. The secret is stored base58 in a file you choose
(default ~/.fomo_wallet.json), readable only by you.

SECURITY:
  * The secret key is the money. Anyone with it can drain the wallet.
  * This module never prints the secret. `info()` shows only the public key.
  * Fund this wallet with your POC bankroll ONLY. Keep it small.

Requires: solders, base58   ->   pip install solders base58
"""
import json
import os
import stat

try:
    from solders.keypair import Keypair
except ImportError:  # pragma: no cover
    Keypair = None

DEFAULT_PATH = os.path.expanduser("~/.fomo_wallet.json")


def _require_solders():
    if Keypair is None:
        raise RuntimeError(
            "solders not installed. Run:  pip install solders base58"
        )


def generate(path=DEFAULT_PATH, overwrite=False):
    """Create a brand-new wallet and save it. Returns the public key (str).

    Refuses to overwrite an existing wallet unless overwrite=True, so you can
    never nuke a funded wallet by accident.
    """
    _require_solders()
    if os.path.exists(path) and not overwrite:
        raise FileExistsError(
            f"A wallet already exists at {path}. Refusing to overwrite. "
            f"Pass overwrite=True only if you are SURE it is empty."
        )
    kp = Keypair()
    secret_b58 = str(kp)  # solders Keypair -> base58 secret string
    data = {"public_key": str(kp.pubkey()), "secret_key_b58": secret_b58}
    with open(path, "w") as f:
        json.dump(data, f)
    # lock file perms to owner-only (0600)
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    return str(kp.pubkey())


def load(path=DEFAULT_PATH):
    """Load the Keypair from disk. Returns a solders Keypair."""
    _require_solders()
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"No wallet at {path}. Create one first:  "
            f"python3 -m fomo_alpha.run wallet-new"
        )
    with open(path) as f:
        data = json.load(f)
    return Keypair.from_base58_string(data["secret_key_b58"])


def pubkey(path=DEFAULT_PATH):
    """Public key string only — safe to log/share."""
    if not os.path.exists(path):
        return None
    with open(path) as f:
        return json.load(f).get("public_key")


def info(path=DEFAULT_PATH):
    """Human summary. NEVER exposes the secret."""
    pk = pubkey(path)
    if pk is None:
        return f"No wallet at {path}."
    return (
        f"Wallet file: {path}\n"
        f"Public key : {pk}\n"
        f"(secret stays in the file, owner-read-only, never printed)"
    )
