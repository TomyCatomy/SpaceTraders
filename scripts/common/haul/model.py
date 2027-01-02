"""What the planner works with. Times are epoch seconds."""
from dataclasses import dataclass, field

BUYS_FROM = ("EXPORT", "EXCHANGE")  # listings a good is bought at
SELLS_TO = ("IMPORT", "EXCHANGE")  # ... and sold at for a price worth a trip


def system_of(waypoint: str) -> str:
    return waypoint.rsplit("-", 1)[0]


@dataclass(frozen=True)
class Quote:
    market: str
    good: str
    listing: str
    buy: int
    sell: int
    volume: int
    at: float  # when the price was read


@dataclass(frozen=True)
class Flow:
    """A purchase ("B") or sale ("S") of ours, made or planned: what moves a price."""
    market: str
    good: str
    side: str
    units: int
    at: float
    planned: bool = False  # not made yet: never part of a price already read


@dataclass(frozen=True)
class Ship:
    symbol: str
    waypoint: str
    capacity: int
    speed: int


@dataclass(frozen=True)
class Lot:
    good: str
    units: int
    cost: int  # expected (0 for goods already aboard)
    revenue: int
    ceiling: int  # pay at most this a unit
    batches: int  # transactions, both sides
    market: str = ""  # where it is bought, when the leg has several buy stops ("": at `Leg.buy`)


@dataclass(frozen=True)
class Leg:
    """Buy `lots` at `buy` and sell them at `sell` (`buy` None: sell what is aboard)."""
    buy: str | None
    sell: str
    lots: tuple[Lot, ...]
    via_buy: tuple[str, ...]  # gates to jump to in turn to the buy market (else to the sell market)
    via_sell: tuple[str, ...]
    profit: int  # net of jumps (a sale of cargo aboard: revenue net of jumps)
    seconds: float
    requests: int
    score: float = 0.0
    flows: tuple[Flow, ...] = field(default=(), compare=False)
    more: tuple[str, ...] = ()  # further buy stops after `buy`, in its system, in order
    discount: int = 0  # of `profit`, not counted on in the choice (age.py, or penalty.py with `penalty_rank`)
    short: int | None = None  # of `profit`, likely not to come in (penalty.py); None: none fitted

    @property
    def value(self) -> int:
        """What the leg is chosen by: `profit` less the discount for old buy prices."""
        return self.profit - self.discount

    @property
    def corrected(self) -> int:
        """What is really expected of the leg."""
        return self.profit - (self.discount if self.short is None else self.short)

    @property
    def per_hour(self) -> float:
        return self.value / max(1.0, self.seconds) * 3600
