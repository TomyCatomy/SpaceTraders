"""The facts the checks judge: plain data, read by observe.py."""
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class FeedFact:
    """One `startup:feed:*` label: its running and lately finished operations."""
    active: bool = False  # an operation of it runs or is starting, and is not paused
    started: datetime | None = None  # the earliest start of those seen
    delivered: dict[str, int] = field(default_factory=dict)  # operation id -> units sold to the maker
    extracts: bool = False  # its input is mined, not bought
    why: str | None = None  # what the running actor says it waits for, or its last error


@dataclass
class GateFact:
    credits: int
    fulfilled: dict[str, int]  # material -> units supplied to the site
    why: str  # what BuildGate says about buying


@dataclass
class MaterialFact:
    """A material a running BuildGate still needs, priced under its ceiling."""
    remaining: int
    price: int
    ceiling: int | None  # None: no cap (BuildGate pays the known price x 1.25)
    bought_at: datetime | None = None  # its latest purchase within `material_idle_seconds`
    why: str | None = None


@dataclass
class ExtractorFact:
    role: str  # "miner", "siphon" or "surveyor"
    site: str
    marks: list[str]  # production marks: a new one means it produced something
    idle_ok: bool = False  # nothing to produce (a surveyor whose site has valid surveys)
    flight: float | None = None  # seconds its flight to the site takes (None: unknown)
    why: str | None = None


@dataclass
class Facts:
    now: datetime
    feeds: dict[str, FeedFact] = field(default_factory=dict)  # by label
    gate: GateFact | None = None  # None: no unfinished gate being bought for, or its site never read
    materials: dict[str, MaterialFact] = field(default_factory=dict)
    extractors: dict[str, ExtractorFact] = field(default_factory=dict)  # by ship
