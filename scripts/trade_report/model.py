"""The window, its buckets, and one row per completed trade or haul."""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

SHUTTLE, POOL, HAUL = "shuttle pool", "freighter pool", "freighter haul"
CLASSES = (SHUTTLE, POOL, HAUL)
FREIGHTER_CAPACITY = 200  # a hold this large is a freighter's (shuttles 40, bulk freighters 490)
BUCKETS = 24
NICE_HOURS = (0.5, 1, 2, 3, 4, 6, 12, 24, 48, 168)


def parse_time(text: str) -> datetime:
    """ISO time; without a zone it is UTC (the ledger's stored form too)."""
    found = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    return found.replace(tzinfo=UTC) if found.tzinfo is None else found.astimezone(UTC)


def system_of(waypoint: str | None) -> str:
    return waypoint.rsplit("-", 1)[0] if waypoint else "?"


@dataclass(frozen=True)
class Window:
    since: datetime
    until: datetime
    bucket: float  # hours

    @classmethod
    def of(cls, since: datetime, until: datetime, bucket: float | None = None) -> "Window":
        hours = (until - since).total_seconds() / 3600
        auto = next((h for h in NICE_HOURS if hours / h <= BUCKETS + 1e-6), hours / BUCKETS)
        return cls(since, until, bucket or auto)

    def __contains__(self, at: datetime) -> bool:
        return self.since <= at < self.until

    @property
    def hours(self) -> float:
        return (self.until - self.since).total_seconds() / 3600

    def index(self, at: datetime) -> int:
        return int((at - self.since).total_seconds() // (self.bucket * 3600))

    def buckets(self) -> list[tuple[datetime, float]]:
        """(start, length in hours); the last one may be shorter."""
        found, start = [], self.since
        while (self.until - start).total_seconds() > 1:
            end = min(self.until, start + timedelta(hours=self.bucket))
            found.append((start, (end - start).total_seconds() / 3600))
            start = end
        return found


@dataclass(frozen=True)
class Deal:
    """A completed trade (bought and all sold) or a finished haul. `net` of a haul is after its jumps."""
    at: datetime  # closed / finished
    ship: str
    cls: str
    good: str
    buy: str | None
    sell: str | None
    cost: int
    revenue: int
    net: int
    expected: int | None = None  # hauls only
    fuel: int = 0  # not in `net`
    jumps: int = 0  # pool trades: not in `net`; hauls: already in it

    @property
    def system(self) -> str:
        return system_of(self.sell)
