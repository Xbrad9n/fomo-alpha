from dataclasses import dataclass, field
from typing import Optional, List


@dataclass
class Position:
    symbol: str
    amount: float                    # exact displayed quantity = the fingerprint
    mint: Optional[str] = None       # resolved later (ticker -> mint)
    usd_value: float = 0.0
    pct_gain: Optional[float] = None


@dataclass
class Trader:
    handle: str
    display_name: str = ""
    portfolio_usd: float = 0.0
    avg_hold_hours: Optional[float] = None
    trade_count: int = 0
    followers: int = 0
    win_rate: Optional[float] = None                 # 0..1 if known
    equity_curve: List[float] = field(default_factory=list)  # usd over window
    positions: List[Position] = field(default_factory=list)
    onchain_address: Optional[str] = None
    early_entry_score: Optional[float] = None        # 0..1, from on-chain layer


@dataclass
class Signal:
    wallet: str
    action: str          # "buy" | "sell"
    mint: str
    symbol: str
    amount: float
    ts: int
    source_tx: str
