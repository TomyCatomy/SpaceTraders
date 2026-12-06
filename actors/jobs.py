"""
Job kinds: what the dispatcher (actors/dispatcher.py) may start for an idle ship.

A job kind is a name and a factory. The factory gets the ship as the dispatcher last saw it (`ShipInfo`) and the
parameters of the policy rule that chose the job, and returns the state of a new top-level actor for that ship, or
None to decline (nothing to do for this ship right now; the dispatcher then tries the next matching rule):

    def make_trade(ship: ShipInfo, params: dict[str, Any]) -> BaseState | None:
        return TradeState(ship=ship.symbol, ...)

    JOBS.register("trade", make_trade, "buy low, sell high")

Register at import time of the module that defines the actor, and import that module before the dispatcher runs (as
for state kinds). The returned state must claim the ship (`ship_lease(ship.symbol)` in its `tree_claims()`): the
lease is how the dispatcher knows the ship is busy; a state that does not claim it is not started.

Factories are pure and quick (no API calls, no awaits): they run inside a dispatcher step. A factory should decline
when there is nothing to do, rather than return a job that finishes at once, because a finished job frees the ship
and wakes the dispatcher, which would ask again.
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from pydantic import BaseModel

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

    @classmethod
    def from_ship(cls, ship: Ship) -> "ShipInfo":
        return cls(symbol=ship.symbol, role=ship.registration.role, frame=ship.frame.symbol,
                   system=ship.nav.systemSymbol, waypoint=ship.nav.waypointSymbol, nav_status=ship.nav.status,
                   arrival=ship.nav.route.arrival, fuel=ship.fuel.current, fuel_capacity=ship.fuel.capacity,
                   cargo_units=ship.cargo.units, cargo_capacity=ship.cargo.capacity)


JobFactory = Callable[[ShipInfo, dict[str, Any]], BaseState | None]


@dataclass(frozen=True)
class Job:
    name: str
    factory: JobFactory
    description: str = ""


class JobRegistry:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    def register(self, name: str, factory: JobFactory, description: str = "") -> Job:
        existing = self._jobs.get(name)
        if existing is not None and existing.factory.__qualname__ != factory.__qualname__:
            raise ValueError(f"job kind {name!r} already registered by {existing.factory.__qualname__}")
        self._jobs[name] = Job(name, factory, description)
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
