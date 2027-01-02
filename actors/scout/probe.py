"""ScoutProbe: one probe parks at or rotates through its markets and re-reads them once per refresh."""
from actors.fetch import FetchMarketState, FetchShipyardState, FetchWaypointsState, known_ship
from actors.scout import errand, ranked
from actors.scout.assign import MAX_FAILURES_IN_ROW, ScoutError, _is_marketplace
from actors.scout.here import (
    here_done,
    here_due,
    here_shipyard_done,
    located,
    read_here,
    read_here_shipyard,
    yard_stale,
)
from actors.scout.probe_state import ProbePhase, ScoutProbeState
from actors.scout.rotation import due_now, move_on
from actors.travel import STATIC_MAX_AGE, TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import BaseState, Status, finished_sub


def _begin(s: ScoutProbeState, ctx: StepContext) -> None:
    if s.round_started is None:
        s.round_started = ctx.clock.now()


def _failed(s: ScoutProbeState, ctx: StepContext, what: str, child: BaseState) -> Outcome:
    s.failures_in_row += 1
    s.last_problem = f"{what} {s.current} failed: {child.last_error}"
    if s.failures_in_row >= MAX_FAILURES_IN_ROW:
        raise ScoutError(f"{s.failures_in_row} failures in a row, last: {s.last_problem}")
    s.arrived = False
    return move_on(s, ctx)


def _chosen(s: ScoutProbeState, ctx: StepContext) -> bool:
    """Whether there is a market to go to: the queued read (`ranked.py`), else the round's next due one."""
    if ranked.rules(s, ctx):
        return ranked.aim(s, ctx)
    return (s.current is not None and s.current not in s.skipped) or due_now(s, ctx)


async def travel(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    if not s.markets:  # a discovery job: fill the cache with the system's waypoints, so the scout job can plan
        return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=ProbePhase.DISCOVERED)
    if s.position is None:  # not known (just started, or after a failed trip): no leaving before reading it
        return Call(known_ship(s.ship, s.failures_in_row > 0), then=ProbePhase.LOCATED)
    held = errand.take(s, ctx)
    if held is not errand.GO_ON:
        return held
    if not s.errand and not _chosen(s, ctx):
        return ProbePhase.TRAVEL  # nothing is due (or queued): asleep
    _begin(s, ctx)
    if s.current == s.position:
        s.arrived = True
        return ProbePhase.READ
    before_leaving = here_due(s, ctx)
    if before_leaving is not None:
        return before_leaving
    s.checked = None
    return Call(TravelState(ship=s.ship, dest=s.current, dock=False), then=ProbePhase.ARRIVED)


async def discovered(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    reader = getattr(ctx.cache, "reader", None)
    # Fail rather than finish when the scout job still could not plan: it would hand out discovery again at once.
    if reader is None or reader.waypoints(s.system) is None:
        raise ScoutError(f"the waypoints of {s.system} did not reach the cache")
    if not any(_is_marketplace(w) for w in waypoints):
        raise ScoutError(f"{s.system} has no marketplace")
    return None


async def arrived(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    trip = finished_sub(s, TravelState, allow_failed=True)
    if trip.status is Status.FAILED:
        s.position = None  # read the ship again before the next trip
        return _failed(s, ctx, "trip to", trip)
    s.arrived, s.position = True, s.current
    if errand.elsewhere(s, ctx) or errand.arrived_at_errand(s, ctx):
        return ProbePhase.TRAVEL  # off to the errand, or waiting there for its timed read
    return ProbePhase.READ


async def read(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    _begin(s, ctx)
    if errand.elsewhere(s, ctx):
        return ProbePhase.TRAVEL
    if ranked.read_meanwhile(s, ctx):
        s.checked = s.current
        return move_on(s, ctx)
    return Call(FetchMarketState(system=s.system, waypoint=s.current, max_age=None), then=ProbePhase.READ_DONE)


async def read_done(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState, allow_failed=True)
    if fetched.status is Status.FAILED:
        return _failed(s, ctx, "read of", fetched)
    s.reads += 1
    s.failures_in_row = 0
    s.last_market, s.last_read_at = fetched.waypoint, fetched.fetched_at
    s.last_goods_priced = len(fetched.result.tradeGoods or [])
    if s.current in s.shipyards and yard_stale(getattr(ctx.cache, "reader", None), s.current, ctx.clock.now()):
        return ProbePhase.SHIPYARD
    s.checked = s.current  # read at this stop: nothing more to read before leaving
    return move_on(s, ctx)


async def read_shipyard(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    return Call(FetchShipyardState(system=s.system, waypoint=s.current, max_age=None), then=ProbePhase.SHIPYARD_DONE)


async def shipyard_done(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchShipyardState, allow_failed=True)
    if fetched.status is Status.FAILED:
        return _failed(s, ctx, "shipyard read of", fetched)
    s.shipyard_reads += 1
    s.last_ships_priced = len(fetched.result.ships or [])
    s.checked = s.current
    return move_on(s, ctx)


class ScoutProbe(Actor[ScoutProbeState]):
    """Steps only `Call` sub-actors (TravelTo reconciles itself): nothing to reconcile."""
    State = ScoutProbeState
    steps = {
        ProbePhase.TRAVEL: travel,
        ProbePhase.DISCOVERED: discovered,
        ProbePhase.LOCATED: located,
        ProbePhase.HERE: read_here,
        ProbePhase.HERE_DONE: here_done,
        ProbePhase.HERE_SHIPYARD: read_here_shipyard,
        ProbePhase.HERE_SHIPYARD_DONE: here_shipyard_done,
        ProbePhase.ARRIVED: arrived,
        ProbePhase.READ: read,
        ProbePhase.READ_DONE: read_done,
        ProbePhase.SHIPYARD: read_shipyard,
        ProbePhase.SHIPYARD_DONE: shipyard_done,
    }
    priority = Priority.BACKGROUND

    @classmethod
    def priority_for(cls, state: ScoutProbeState) -> int:
        return errand.priority(state, cls.priority)

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ScoutError) or is_permanent_error(error)
