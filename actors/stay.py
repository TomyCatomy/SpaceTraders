"""
Stay: keep a ship at a waypoint until cancelled.

For a ship whose job is to be somewhere: a probe parked at a shipyard, so the shipyard's prices reach the cache
whenever it is read and BuyShips can buy there at once, with no presence ship of its own (it never commands this
ship: a purchase only needs one of our ships at the waypoint). The actor flies there (`Call(TravelState)`, docking
unless `dock=False`), then holds the ship's lease and waits (`awaiting_nudge`, no requests) until cancelled, so the
dispatcher never gives the ship other work. A nudge (or a restart) re-checks the ship from a fresh read and flies it
back if it moved.

The `stay` job: `params.waypoint` (required), `params.dock` (default true). Declines a ship of another system.
"""
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from actors.fetch import FetchShipState
from actors.jobs import JOBS, ShipInfo
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, finished_sub


class StayPhase(StrEnum):
    SHIP = "SHIP"  # read the ship (where is it?)
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    STAY = "STAY"  # there: wait until cancelled (or nudged to look again)


class StayState(BaseState):
    kind: Literal["stay"] = "stay"
    phase: StayPhase = StayPhase.SHIP

    ship: str
    at: str  # the waypoint to stay at (in the ship's system)
    dock: bool = True

    since: datetime | None = None  # when it last got there

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}


async def fetch_ship(s: StayState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=StayPhase.SAW_SHIP)


async def saw_ship(s: StayState, ctx: StepContext) -> Outcome:
    nav = finished_sub(s, FetchShipState).result.nav
    wanted = "DOCKED" if s.dock else "IN_ORBIT"
    if nav.waypointSymbol == s.at and nav.status == wanted:
        return _stay(s, ctx)
    return Call(TravelState(ship=s.ship, dest=s.at, dock=s.dock), then=StayPhase.ARRIVED)


async def arrived(s: StayState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return _stay(s, ctx)


async def stay(s: StayState, ctx: StepContext) -> Outcome:
    return StayPhase.SHIP  # nudged: look again (it stays parked otherwise)


def _stay(s: StayState, ctx: StepContext) -> Outcome:
    s.since = s.since or ctx.clock.now()
    s.awaiting_nudge = True
    return StayPhase.STAY


class Stay(Actor[StayState]):
    State = StayState
    steps = {
        StayPhase.SHIP: fetch_ship,
        StayPhase.SAW_SHIP: saw_ship,
        StayPhase.ARRIVED: arrived,
        StayPhase.STAY: stay,
    }
    priority = Priority.BACKGROUND

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)


def stay_job(ship: ShipInfo, params: dict[str, Any]) -> StayState | None:
    """Keep this ship at `params["waypoint"]` until cancelled (`dock`: default true)."""
    waypoint = params["waypoint"]
    if not waypoint.startswith(ship.system + "-"):
        return None
    return StayState(ship=ship.symbol, at=waypoint, dock=bool(params.get("dock", True)))


JOBS.register("stay", stay_job, "keep the ship at params.waypoint (dock: params.dock, default true) until cancelled, "
                                "e.g. a probe at a shipyard")
