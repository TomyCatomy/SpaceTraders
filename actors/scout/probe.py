"""ScoutProbe: one probe parks at or rotates through its markets and re-reads them once per refresh."""
from actors.fetch import FetchMarketState, FetchShipyardState, FetchWaypointsState
from actors.scout.assign import MAX_FAILURES_IN_ROW, ScoutError, _is_marketplace
from actors.scout.probe_state import ProbePhase, ScoutProbeState
from actors.travel import STATIC_MAX_AGE, TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import BaseState, Status, finished_sub


def _market(s: ScoutProbeState) -> str:
    return s.markets[s.cursor]


def _begin(s: ScoutProbeState, ctx: StepContext) -> None:
    if s.round_started is None:
        s.round_started = ctx.clock.now()


def _move_on(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    """Done with the current market (read or skipped): next market, or end the round and wait for the next one."""
    s.cursor += 1
    if s.cursor < len(s.markets):
        return ProbePhase.TRAVEL
    s.cursor = 0
    s.rounds += 1
    if s.max_rounds is not None and s.rounds >= s.max_rounds:
        return None
    s.round_started = max(ctx.clock.now(), s.round_started + s.refresh)
    if s.round_started > ctx.clock.now():
        s.busy_until = s.round_started
    return ProbePhase.READ if len(s.markets) == 1 and s.arrived else ProbePhase.TRAVEL


def _failed(s: ScoutProbeState, ctx: StepContext, what: str, child: BaseState) -> Outcome:
    s.failures_in_row += 1
    s.last_problem = f"{what} {_market(s)} failed: {child.last_error}"
    if s.failures_in_row >= MAX_FAILURES_IN_ROW:
        raise ScoutError(f"{s.failures_in_row} failures in a row, last: {s.last_problem}")
    s.arrived = False
    return _move_on(s, ctx)


async def travel(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    if not s.markets:  # a discovery job: fill the cache with the system's waypoints, so the scout job can plan
        return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=ProbePhase.DISCOVERED)
    _begin(s, ctx)
    return Call(TravelState(ship=s.ship, dest=_market(s), dock=False), then=ProbePhase.ARRIVED)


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
        return _failed(s, ctx, "trip to", trip)
    s.arrived = True
    return ProbePhase.READ


async def read(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    _begin(s, ctx)
    return Call(FetchMarketState(system=s.system, waypoint=_market(s), max_age=None), then=ProbePhase.READ_DONE)


async def read_done(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState, allow_failed=True)
    if fetched.status is Status.FAILED:
        return _failed(s, ctx, "read of", fetched)
    s.reads += 1
    s.failures_in_row = 0
    s.last_market, s.last_read_at = fetched.waypoint, fetched.fetched_at
    s.last_goods_priced = len(fetched.result.tradeGoods or [])
    return ProbePhase.SHIPYARD if _market(s) in s.shipyards else _move_on(s, ctx)


async def read_shipyard(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    return Call(FetchShipyardState(system=s.system, waypoint=_market(s), max_age=None),
                then=ProbePhase.SHIPYARD_DONE)


async def shipyard_done(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchShipyardState, allow_failed=True)
    if fetched.status is Status.FAILED:
        return _failed(s, ctx, "shipyard read of", fetched)
    s.shipyard_reads += 1
    s.last_ships_priced = len(fetched.result.ships or [])
    return _move_on(s, ctx)


class ScoutProbe(Actor[ScoutProbeState]):
    """Steps only `Call` sub-actors (TravelTo reconciles itself), so there is nothing to reconcile here."""
    State = ScoutProbeState
    steps = {
        ProbePhase.TRAVEL: travel,
        ProbePhase.DISCOVERED: discovered,
        ProbePhase.ARRIVED: arrived,
        ProbePhase.READ: read,
        ProbePhase.READ_DONE: read_done,
        ProbePhase.SHIPYARD: read_shipyard,
        ProbePhase.SHIPYARD_DONE: shipyard_done,
    }
    priority = Priority.BACKGROUND

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ScoutError) or is_permanent_error(error)
