"""What the investment rules remember across restarts (`ExpandProgress.growth`)."""
from datetime import datetime

from pydantic import BaseModel


class Order(BaseModel):
    """A freighter order sent: when, and the systems its ships go to."""
    at: datetime
    systems: list[str]


class Candidate(BaseModel):
    """A system a freighter could be bought for, as last ranked."""
    system: str
    market: str  # where it is delivered
    values: list[float]  # credits/h of the first, second, ... freighter there
    jumps: int  # from home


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
    yards_at: datetime | None = None
    cut_at: datetime | None = None  # when shuttles and contracts were ended (for good)
