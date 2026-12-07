"""
Job kinds: what the dispatcher (actors/dispatcher.py) may start for an idle ship.

A job kind is a name and a factory. The factory gets the ship as the dispatcher last saw it (`ShipInfo`) and the
parameters of the policy rule that chose the job, and returns the state of a new top-level actor for that ship, or
None to decline (nothing to do for this ship right now; the dispatcher then tries the next matching rule):

    def make_mine(ship: ShipInfo, params: dict[str, Any]) -> BaseState | None:
        return MineState(ship=ship.symbol, ...)

    JOBS.register("mine", make_mine, "extract ore")

Register at import time of the module that defines the actor, and import that module before the dispatcher runs (as
for state kinds). The returned state must claim the ship (`ship_lease(ship.symbol)` in its `tree_claims()`): the
lease is how the dispatcher knows the ship is busy; a state that does not claim it is not started.

Factories are pure and quick (no API calls, no awaits): they run inside a dispatcher step. A factory should decline
when there is nothing to do, rather than return a job that finishes at once, because a finished job frees the ship
and wakes the dispatcher, which would ask again.

A factory that needs more than the ship to decide (e.g. cached market prices) registers with `wants_context=True`
and is then called with a third argument, a `JobContext` (the dispatcher's clock time, the context's cache, with
its `CacheReader` as `reader` when it has one, and the current leases). Two-argument factories are called as before.
The `trade` job (actors/trade.py) is one:

    def trade_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> TradeState | None:
        if context.reader is None: return None   # nothing to plan from
        ...

    JOBS.register("trade", trade_job, "...", wants_context=True)

`JobContext` also carries `idle_ships` (every ship the dispatcher considers idle now, this one included) and
`running()` (live states of the running top-level actors), for jobs that split work among ships without a shared
parent; the `scout` job (actors/scout.py) uses both.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from pydantic import BaseModel, computed_field

from actors.travel import TravelState
from models.fleet.ship import Ship
from runtime.state import BaseState


class ShipInfo(BaseModel):
    """What the dispatcher knows about a ship from its last scan (`GET /my/ships`)."""
    symbol: str
    role: str  # registration role, e.g. COMMAND, EXCAVATOR, HAULER, SATELLITE
    frame: str  # frame symbol, e.g. FRAME_FRIGATE, FRAME_PROBE
    system: str
    waypoint: str  # where it is, or where it is going while IN_TRANSIT
    nav_status: str  # DOCKED, IN_ORBIT, IN_TRANSIT
    arrival: datetime | None = None
    fuel: int = 0
    fuel_capacity: int = 0
    cargo_units: int = 0
    cargo_capacity: int = 0
    mounts: list[str] = []  # mount symbols, e.g. MOUNT_SURVEYOR_I, MOUNT_MINING_LASER_II (empty in older scans)

    @computed_field
    @property
    def can_survey(self) -> bool:
        """Has a surveyor mount (MOUNT_SURVEYOR_I/II/III)."""
        return any(m.startswith("MOUNT_SURVEYOR") for m in self.mounts)

    @classmethod
    def from_ship(cls, ship: Ship) -> "ShipInfo":
        return cls(symbol=ship.symbol, role=ship.registration.role, frame=ship.frame.symbol,
                   system=ship.nav.systemSymbol, waypoint=ship.nav.waypointSymbol, nav_status=ship.nav.status,
                   arrival=ship.nav.route.arrival, fuel=ship.fuel.current, fuel_capacity=ship.fuel.capacity,
                   cargo_units=ship.cargo.units, cargo_capacity=ship.cargo.capacity,
                   mounts=[m.symbol for m in ship.mounts])


@dataclass(frozen=True)
class JobContext:
    """What a `wants_context` factory may look at besides the ship. Read only; factories still make no API calls."""
    now: datetime
    cache: Any = None  # the StepContext's FetchCache (e.g. SqlFetchCache), or None
    leases: Mapping[str, list[str]] = field(default_factory=dict)  # resource -> holders (LeaseTable.snapshot())
    # The ships the dispatcher considers idle right now (this one included), for jobs that share work among ships.
    idle_ships: Mapping[str, ShipInfo] = field(default_factory=dict)
    # Returns the live states of the running top-level actors (e.g. to see what other jobs already cover).
    running_states: Callable[[], list[BaseState]] | None = None

    def running(self) -> list[BaseState]:
        """Live states of the running top-level actors; [] when the context was built without them."""
        return [] if self.running_states is None else list(self.running_states())

    @property
    def reader(self) -> Any:
        """The cache's `CacheReader` (runtime/cache.py), or None when there is no cache or it has no reader."""
        return getattr(self.cache, "reader", None)


# (ship, params) -> state | None, or with `wants_context=True` (ship, params, JobContext) -> state | None
JobFactory = Callable[..., BaseState | None]


@dataclass(frozen=True)
class Job:
    name: str
    factory: JobFactory
    description: str = ""
    wants_context: bool = False  # call the factory with a JobContext as third argument

    def build(self, ship: ShipInfo, params: dict[str, Any], context: JobContext | None = None) -> BaseState | None:
        """Run the factory. A `wants_context` factory needs `context`; it gets an empty one (no cache) without."""
        if not self.wants_context:
            return self.factory(ship, params)
        if context is None:
            context = JobContext(now=datetime.now(timezone.utc))
        return self.factory(ship, params, context)


class JobRegistry:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    def register(self, name: str, factory: JobFactory, description: str = "", *, wants_context: bool = False) -> Job:
        existing = self._jobs.get(name)
        if existing is not None and existing.factory.__qualname__ != factory.__qualname__:
            raise ValueError(f"job kind {name!r} already registered by {existing.factory.__qualname__}")
        self._jobs[name] = Job(name, factory, description, wants_context)
        return self._jobs[name]

    def get(self, name: str) -> Job:
        try:
            return self._jobs[name]
        except KeyError:
            raise LookupError(f"unknown job kind {name!r}; is the module registering it imported?") from None

    def __contains__(self, name: str) -> bool:
        return name in self._jobs

    def describe(self) -> list[dict[str, str]]:
        """Every registered job kind, JSON-ready (for a front end listing what a policy may use)."""
        return [{"name": job.name, "description": job.description} for job in self._jobs.values()]


JOBS = JobRegistry()  # the process-wide registry the dispatcher uses


# --- built-in job kinds --------------------------------------------------------------------------------------------

def station(ship: ShipInfo, params: dict[str, Any]) -> BaseState | None:
    """Keep a ship at `params["waypoint"]` (in its own system): travel there unless it is there or on its way."""
    waypoint = params["waypoint"]
    if ship.waypoint == waypoint:
        return None
    return TravelState(ship=ship.symbol, dest=waypoint, dock=params.get("dock", True))


JOBS.register("station", station, "travel to params.waypoint (dock: params.dock, default true) and stay there")
