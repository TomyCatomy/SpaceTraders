"""ProspectSystems' steps: the home gate, its construction, then each neighbour's waypoints and markets."""
from actors.fetch import FetchConstructionState, FetchJumpGateState, FetchMarketState, FetchWaypointsState
from actors.prospect.state import ProspectPhase, ProspectState
from actors.travel import STATIC_MAX_AGE
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.systems.waypoint import Waypoint
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.cache import system_of
from runtime.state import finished_sub


async def waypoints(s: ProspectState, ctx: StepContext) -> Outcome:
    return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=ProspectPhase.SAW_WAYPOINTS)


async def saw_waypoints(s: ProspectState, ctx: StepContext) -> Outcome:
    gate = _gate(finished_sub(s, FetchWaypointsState).result)
    if gate is None:
        s.reason = f"{s.system} has no jump gate"
        return None
    s.gate, s.gate_under_construction = gate.symbol, bool(gate.isUnderConstruction)
    return Call(FetchJumpGateState(system=s.system, waypoint=gate.symbol, max_age=STATIC_MAX_AGE),
                then=ProspectPhase.SAW_GATE)


async def saw_gate(s: ProspectState, ctx: StepContext) -> Outcome:
    s.connections = list(finished_sub(s, FetchJumpGateState).result.connections)
    s.systems_todo = [system_of(gate) for gate in s.connections]
    if s.gate_under_construction:
        return Call(FetchConstructionState(system=s.system, waypoint=s.gate), then=ProspectPhase.SAW_CONSTRUCTION)
    return _next(s)


async def saw_construction(s: ProspectState, ctx: StepContext) -> Outcome:
    s.construction = finished_sub(s, FetchConstructionState).result
    return _next(s)


async def saw_system(s: ProspectState, ctx: StepContext) -> Outcome:
    found = finished_sub(s, FetchWaypointsState).result
    system = s.systems_todo.pop(0)
    gate = next((w for w in found if w.symbol in s.connections), None)
    s.neighbour_gates[system] = None if gate is None else bool(gate.isUnderConstruction)
    s.markets_todo += [w.symbol for w in found if any(t.symbol == "MARKETPLACE" for t in w.traits or [])]
    return _next(s)


async def saw_market(s: ProspectState, ctx: StepContext) -> Outcome:
    finished_sub(s, FetchMarketState)
    s.markets_todo.pop(0)
    s.markets_read += 1
    return _next(s)


def _next(s: ProspectState) -> Outcome:
    """The next read: a neighbour's market, else a neighbour's waypoints, else done."""
    if s.markets_todo:
        market = s.markets_todo[0]
        return Call(FetchMarketState(system=system_of(market), waypoint=market, max_age=STATIC_MAX_AGE),
                    then=ProspectPhase.SAW_MARKET)
    if s.systems_todo:
        return Call(FetchWaypointsState(system=s.systems_todo[0], max_age=STATIC_MAX_AGE),
                    then=ProspectPhase.SAW_SYSTEM)
    return None


def _gate(found: list[Waypoint]) -> Waypoint | None:
    return next((w for w in found if w.type == "JUMP_GATE"), None)


class ProspectSystems(Actor[ProspectState]):
    State = ProspectState
    steps = {
        ProspectPhase.WAYPOINTS: waypoints,
        ProspectPhase.SAW_WAYPOINTS: saw_waypoints,
        ProspectPhase.SAW_GATE: saw_gate,
        ProspectPhase.SAW_CONSTRUCTION: saw_construction,
        ProspectPhase.SAW_SYSTEM: saw_system,
        ProspectPhase.SAW_MARKET: saw_market,
    }
    priority = Priority.BACKGROUND

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)
