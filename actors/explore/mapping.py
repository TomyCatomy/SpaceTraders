"""Explore's map reads: a reached system's gate and connections, and whether each neighbour's gate is built."""
from actors.explore.state import ExplorePhase, ExploreState, GateRec
from actors.fetch import FetchJumpGateState, FetchWaypointsState
from actors.jump import system_of
from actors.travel import STATIC_MAX_AGE
from models.systems.waypoint import Waypoint
from runtime.actor import Call, Outcome, StepContext
from runtime.state import finished_sub


def next_read(s: ExploreState, ctx: StepContext) -> Outcome:
    """The next map read: a neighbour's waypoints, else a reached system's, else back to planning (at once: with
    children running a node would otherwise wait for one to finish)."""
    if s.neighbour_todo:
        return Call(FetchWaypointsState(system=s.neighbour_todo[0], max_age=STATIC_MAX_AGE),
                    then=ExplorePhase.SAW_NEIGHBOUR)
    if s.to_map:
        return Call(FetchWaypointsState(system=s.to_map[0], max_age=STATIC_MAX_AGE), then=ExplorePhase.SAW_WAYPOINTS)
    s.busy_until = ctx.clock.now()
    return ExplorePhase.PLAN


def _gate(found: list[Waypoint]) -> Waypoint | None:
    return next((w for w in found if w.type == "JUMP_GATE"), None)


async def saw_waypoints(s: ExploreState, ctx: StepContext) -> Outcome:
    system, gate = s.to_map[0], _gate(finished_sub(s, FetchWaypointsState).result)
    s.gates[system] = GateRec(gate=None if gate is None else gate.symbol,
                              built=False if gate is None else not gate.isUnderConstruction)
    if not s.gates[system].built:
        s.to_map.pop(0)  # nothing to jump through: mapped, with no links
        s.systems[system].mapped = True
        return next_read(s, ctx)
    return Call(FetchJumpGateState(system=system, waypoint=gate.symbol, max_age=STATIC_MAX_AGE),
                then=ExplorePhase.SAW_GATE)


async def saw_gate(s: ExploreState, ctx: StepContext) -> Outcome:
    system = s.to_map.pop(0)
    links = {system_of(g): g for g in finished_sub(s, FetchJumpGateState).result.connections}
    s.gates[system].links = links
    s.systems[system].mapped = True
    s.neighbour_todo += [other for other in links if other not in s.neighbour_todo
                         and (other not in s.gates or s.gates[other].built is None)]
    return next_read(s, ctx)


async def saw_neighbour(s: ExploreState, ctx: StepContext) -> Outcome:
    system, found = s.neighbour_todo.pop(0), finished_sub(s, FetchWaypointsState).result
    gate = _gate(found)
    s.gates[system] = GateRec(gate=None if gate is None else gate.symbol,
                              built=False if gate is None else not gate.isUnderConstruction)
    return next_read(s, ctx)
