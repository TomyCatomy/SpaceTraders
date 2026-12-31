"""The expand script's record: the exploration it manages, the systems found and the money it last measured."""
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from scripts.common.progress import Record
from scripts.expand.growth_record import Growth


class ExpandPhase(StrEnum):
    WAIT_GATE = "WAIT_GATE"  # the home gate is not complete yet
    START = "START"  # no exploration runs
    EXPLORE = "EXPLORE"  # it runs; the claim limit follows the money
    DONE = "DONE"  # every system reachable through built gates is claimed and read


class Found(BaseModel):
    """A claimed system and what was read of it."""
    depth: int
    reached: bool = False
    read: bool = False  # its first full market read is complete
    markets: int = 0
    shipyards: list[str] = []  # the ship types sold there
    asteroids: int = 0
    gas_giants: int = 0


class SystemMarket(BaseModel):
    """A system's trading as this script manages it."""
    size: int | None = None  # ships the pool should have (None: not judged yet)
    sized_at: datetime | None = None
    dry_since: datetime | None = None  # since when no route pays there and nothing is measured
    quote: int = 0  # the best route's credits/h for one trader, as last read
    factor: float = 1.0  # measured earnings over planned ones: corrects the estimate from prices
    factor_at: datetime | None = None
    surplus_since: datetime | None = None  # since when the pool has had more ships than it keeps
    values: tuple[float, ...] = ()  # credits/h each ship would add, as its routes were last read (markets/values.py)
    valued_at: datetime | None = None


class ClaimCheck(BaseModel):
    """The last hourly look at the trade profit (claim_check.py)."""
    at: datetime | None = None
    profit: int = 0  # of the completed trades and hauls in the window ending then
    peak: int = 0  # the best such window of the run
    claim: bool = False  # the verdict: `claim_drop` or more below the peak


class ExpandProgress(Record):
    phase: str = ExpandPhase.WAIT_GATE
    operation_id: str | None = None  # the exploration this script started or adopted
    probes: list[str] = []  # the exploration's probes, as last seen (seeds of a restart)
    systems: dict[str, Found] = {}
    routes: list[str] = []  # the best trade routes between systems, as last priced
    money: dict[str, float] = {}  # the latest measured values (money.py)
    idle_since: datetime | None = None  # since when the exploration has nothing left to do
    surveyed_at: datetime | None = None
    routed_at: datetime | None = None  # the routes between systems
    markets: dict[str, SystemMarket] = {}
    command_mode: str | None = None  # the command ship's "contract" or "trade" (None: not looked yet)
    command_mode_at: datetime | None = None  # its last change (None: none to hold)
    sent: dict[str, tuple[str, datetime]] = {}  # ship -> the system it was sent to, and when
    moved: dict[str, datetime] = {}  # ship -> when it was last sent to another system
    reset_at: datetime | None = None  # the next server reset: ships must pay back before it
    freed: list[str] = []  # the ended extraction's transports that have not sold their hold yet (scrap.py)
    ship_fund: int = 0  # what is saved for the next trader or the jumps (budget.py)
    freighter_fund: int = 0  # what is saved for the next freighter
    growth: Growth = Growth()
    claim_check: ClaimCheck = ClaimCheck()
    joined: dict[str, datetime] = {}  # trade pool member -> since when it was seen as one (markets/stale.py)
    dried: dict[str, datetime] = {}  # system -> when an idle ship left its pool: it gets none for a while
    idle_traders: int = 0  # small traders with no sale lately, and read systems waiting for a ship (claims.py)
    backlog: int | None = None  # None: not counted yet
    waiting: list[str] = []  # ... those systems, best route first (tiers/)
    tiers: str = ""  # markets and oldest price per tier, as last worked out
    waterline: str = ""  # the best market read the ranking last left unqueued (hq/ranking/)
