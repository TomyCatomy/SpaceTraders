"""The steps that look for a shipyard in another system: breadth first through built gates, one read per step."""
from datetime import timedelta

from actors.fetch import FetchJumpGateState, FetchWaypointsState
from actors.jump import gate_building, system_of
from actors.scrap.state import NoShipyard, ScrapPhase, ScrapShipState
from actors.scrap.yards import nearest, yards_in
from actors.travel import TravelState
from models.systems.waypoint import Waypoint
from runtime.actor import Call, Outcome, StepContext
from runtime.state import Status, finished_sub

MAX_JUMPS = 3
ANY_AGE = timedelta(days=36_500)  # traits and connections rarely change: whatever the cache has will do
BUILDING_AGE = timedelta(days=1)  # but a gate seen under construction longer ago than this may be built now


def search_from(s: ScrapShipState, ctx: StepContext, waypoints: list[Waypoint]) -> Outcome:
    """The ship's system has no shipyard: start searching from its gate."""
    gate = next((w for w in waypoints if w.type == "JUMP_GATE"), None)
    if gate is None:
        raise _unreachable(s)
    if gate_building(getattr(ctx.cache, "reader", None), gate):
        return Call(FetchWaypointsState(system=s.system), then=ScrapPhase.HOME_GATE)
    return _start(s, gate.symbol)


async def home_gate(s: ScrapShipState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    gate = next((w for w in waypoints if w.type == "JUMP_GATE"), None)
    if gate is None or gate_building(getattr(ctx.cache, "reader", None), gate):
        raise _unreachable(s)
    return _start(s, gate.symbol)


async def links(s: ScrapShipState, ctx: StepContext) -> Outcome:
    if s.expand:
        system = s.expand[0]
        read = FetchJumpGateState(system=system, waypoint=s.gates[system], max_age=ANY_AGE)
        return Call(read, then=ScrapPhase.SAW_LINKS)
    s.depth += 1
    reader = getattr(ctx.cache, "reader", None)
    s.todo.sort(key=lambda system: (reader is None or not reader.shipyards(system), system))
    return ScrapPhase.SEEK


async def saw_links(s: ScrapShipState, ctx: StepContext) -> Outcome:
    system = s.expand.pop(0)
    fetched = finished_sub(s, FetchJumpGateState, allow_failed=True)  # an unreadable gate leads nowhere
    for gate in fetched.result.connections if fetched.status is Status.DONE else []:
        found = system_of(gate)
        if found not in s.paths:
            s.paths[found], s.gates[found] = [*s.paths[system], gate], gate
            s.todo.append(found)
    return ScrapPhase.LINKS


async def seek(s: ScrapShipState, ctx: StepContext) -> Outcome:
    if s.todo:
        return Call(FetchWaypointsState(system=s.todo[0], max_age=ANY_AGE), then=ScrapPhase.SAW_SYSTEM)
    if s.depth >= MAX_JUMPS or not s.expand:
        raise _unreachable(s)
    return ScrapPhase.LINKS


async def saw_system(s: ScrapShipState, ctx: StepContext) -> Outcome:
    system = s.todo[0]
    fetched = finished_sub(s, FetchWaypointsState, allow_failed=True)
    waypoints = fetched.result if fetched.status is Status.DONE else []
    gate = next((w for w in waypoints if w.symbol == s.gates[system]), None)
    building = gate is not None and gate_building(getattr(ctx.cache, "reader", None), gate)
    if building and ctx.clock.now() - fetched.fetched_at > BUILDING_AGE:
        return Call(FetchWaypointsState(system=system, max_age=BUILDING_AGE), then=ScrapPhase.SAW_SYSTEM)
    s.todo.pop(0)
    if gate is None or building:
        return ScrapPhase.SEEK
    if not (yards := yards_in(ctx, system, waypoints)):
        s.expand.append(system)
        return ScrapPhase.SEEK
    s.waypoint = nearest(waypoints, yards, gate.symbol)
    trip = TravelState(ship=s.ship, dest=s.waypoint, dock=True, allow_jump=True, via=s.paths[system],
                       drift_escape=True)  # the escape reserve also fuels the flight from the far gate
    return Call(trip, then=ScrapPhase.ARRIVED)


def _start(s: ScrapShipState, gate: str) -> Outcome:
    s.paths, s.gates, s.expand, s.todo, s.depth = {s.system: []}, {s.system: gate}, [s.system], [], 0
    return ScrapPhase.LINKS


def _unreachable(s: ScrapShipState) -> NoShipyard:
    return NoShipyard(f"no shipyard in {s.system} or within {MAX_JUMPS} jumps to scrap {s.ship} at")
