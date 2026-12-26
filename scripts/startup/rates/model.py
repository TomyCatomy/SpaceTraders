"""The measured rates: the contract between the estimators and the planner."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class MarketRate:
    """Buying a gate material at one market. Price model: a lot of `lot` units raises the price by the share `step`;
    idle, the gap to `resting` closes exponentially at `recovery` per hour."""
    good: str
    market: str
    price: int  # last seen
    resting: int  # where it rests without our buying
    lot: int  # trade volume
    step: float
    recovery: float
    samples: int = 0  # observations behind `step` and `recovery`; 0: defaults, not measured


@dataclass(frozen=True)
class TradeRate:
    """Credits per hour one more cargo ship in the trade pool earns."""
    per_ship_hour: float
    ships: int  # pool size it was measured at
    samples: int = 0
    least_ship_hour: float | None = None  # the pool's least profitable ship now: what a new one is taken to earn


@dataclass(frozen=True)
class FeedRate:
    """What feeding a material's maker does: `recovery_gain` is added to its `recovery` per 100 units of inputs
    delivered per hour (0: no effect seen)."""
    good: str
    recovery_gain: float
    cost_per_unit: float  # net credits lost (positive) or gained (negative) per unit of input delivered
    samples: int = 0


@dataclass(frozen=True)
class Rates:
    markets: dict[str, MarketRate] = field(default_factory=dict)  # by gate material
    trade: TradeRate | None = None
    feeding: dict[str, FeedRate] = field(default_factory=dict)  # by gate material
