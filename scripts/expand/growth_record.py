"""What the investment rules remember across restarts (`ExpandProgress.growth`)."""
from datetime import datetime

from pydantic import BaseModel


class Order(BaseModel):
    """A freighter order sent: when, and the systems its ships go to."""
    at: datetime
    systems: list[str]
    actor_id: str | None = None  # the BuyShips actor, to see how it ended


class Candidate(BaseModel):
    """A system a freighter could be bought for, as last ranked."""
    system: str
    market: str  # where it is delivered
    values: list[float]  # credits/h of the first, second, ... freighter there
    jumps: int  # from home
    yard_jumps: int | None = None  # from the freighter's seller (None: no seller's way known)
    yard_price: int | None = None  # ... and its price


class YardProbe(BaseModel):
    """A probe being sent to (or bought for) a freighter seller."""
    at: datetime
    ship: str | None = None  # None: ordered


class Growth(BaseModel):
    mode: str = "buy"  # "buy" freighters, "explore" instead, or "halt" all ship investment
    reason: str = ""  # ... and why, when not "buy"
    samples: list[tuple[datetime, int]] = []  # freighters owned, a sample a tick
    covered: float = 0.0  # seconds measured with a freighter owned
    peak: float | None = None  # the best profit per freighter ship-hour of a full window
    rate: float | None = None  # ... and the latest window's
    busy: dict[str, datetime] = {}  # freighter -> when it last had a trade under way
    orders: list[Order] = []
    planned: list[str] = []  # the systems of the order being sent
    candidates: list[Candidate] = []
    ranked_at: datetime | None = None
    probe_cap: int | None = None  # the exploration's `max_spend` now
    floor_dropped_at: datetime | None = None  # rule 3's last drop (the top-up moves the budget's `dropped_at` too)
    topup_at: datetime | None = None  # the earnings up to here have been topped up from (topup.py)
    extra: int = 0  # the top-up's money in the explore budget's drop, unspent
    extra_given: int = 0  # ... as it was after the last top-up
    shuttle_wanted: bool | None = None  # rule 2 is still to be done (None: not looked yet)
    freighter_at: datetime | None = None  # when the first freighter was seen bought: rule 2 goes, shuttles are sold
    shed_at: datetime | None = None  # when shuttles were last sold
    selling: list[str] = []  # the shuttles being sold, until they are gone
    yards_at: datetime | None = None
    yard_probes: dict[str, YardProbe] = {}  # seller's waypoint -> the probe on its way there
    cut_at: datetime | None = None  # when contracts were ended (for good)
