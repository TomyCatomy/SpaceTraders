"""Explore's map reads: a reached system's gate and connections, and whether each neighbour's gate is built.

A gate under construction is never taken from the cache (it is read again fresh), and never remembered for good
(`recheck` queues it again; a gate already known is then looked at by itself, one request)."""
from datetime import datetime, timedelta
from typing import Any

from actors.explore.state import ExplorePhase, ExploreState, GateRec
from actors.fetch import FetchJumpGateState, FetchWaypointsState, FetchWaypointState
from actors.jump import system_of
from actors.travel import STATIC_MAX_AGE
from models.systems.waypoint import Waypoint
from runtime.actor import Call, Outcome, StepContext
from runtime.state import finished_sub

RECHECK = timedelta(hours=4)  #: how often a gate still under construction is looked at again
MAP_BATCH = 6  #: map reads between two decisions: a long backlog must not keep probes waiting


def unmapped(s: ExploreState) -> bool:
    return bool(s.to_map or s.neighbour_todo)


def next_read(s: ExploreState, ctx: StepContext) -> Outcome:
    """The next map read: a neighbour's waypoints, else a reached system's; after MAP_BATCH of them, or with none
    left, back to planning (at once: with children running a node would otherwise wait for one to finish)."""
    batch_done = s.map_reads >= MAP_BATCH
    s.map_reads += not batch_done and unmapped(s)
    if unmapped(s) and not batch_done and (call := _look_at_gate(s, (s.neighbour_todo or s.to_map)[0])):
        return call
    if s.neighbour_todo and not batch_done:
        return Call(FetchWaypointsState(system=s.neighbour_todo[0], max_age=STATIC_MAX_AGE),
                    then=ExplorePhase.SAW_NEIGHBOUR)
    if s.to_map and not batch_done:
        return Call(FetchWaypointsState(system=s.to_map[0], max_age=STATIC_MAX_AGE), then=ExplorePhase.SAW_WAYPOINTS)
    s.busy_until = ctx.clock.now()
    return ExplorePhase.PLAN


def _look_at_gate(s: ExploreState, system: str) -> Call | None:
    """The read of a gate already known to be under construction: it alone, not its system's waypoints."""
    rec = s.gates.get(system)
    if rec is None or rec.gate is None or rec.built is not False:
        return None
    return Call(FetchWaypointState(system=system, waypoint=rec.gate), then=ExplorePhase.SAW_RECHECK)


def _gate(found: list[Waypoint]) -> Waypoint | None:
    return next((w for w in found if w.type == "JUMP_GATE"), None)


def _rec(found: list[Waypoint]) -> GateRec:
    gate = _gate(found)
    return GateRec(gate=None if gate is None else gate.symbol, built=gate is not None and not gate.isUnderConstruction,
                   markets=_marketplaces(found))


def _marketplaces(found: list[Waypoint]) -> int:
    return sum(1 for w in found if any(t.symbol == "MARKETPLACE" for t in w.traits or []))


def count_markets(s: ExploreState, reader: Any) -> None:
    """Count the markets of systems stored before they were counted, from the cached waypoints."""
    for system, rec in s.gates.items():
        known = None if rec.markets is not None else reader.waypoints(system)
        if known is not None:
            rec.markets = _marketplaces(known.value)


def recheck(s: ExploreState, now: datetime) -> None:
    """Queue every gate last seen under construction again, `RECHECK` after the last time."""
    if s.gates_checked is None:
        s.gates_checked = now
    if s.rechecked or now - s.gates_checked < RECHECK:  # a slow round of map reads must not starve the decision
        return
    s.gates_checked, s.rechecked = now, True
    for system, rec in s.gates.items():
        if rec.gate is None or rec.built is not False:
            continue
        queue = s.to_map if system in s.systems and s.systems[system].reached else s.neighbour_todo
        if system not in queue:
            queue.append(system)


def _again(s: ExploreState, system: str, gate: Waypoint | None) -> bool:
    """A gate that says under construction may say so from the cache: read it once more, fresh."""
    s.fresh = not s.fresh and gate is not None and gate.isUnderConstruction
    return s.fresh


async def saw_waypoints(s: ExploreState, ctx: StepContext) -> Outcome:
    system, found = s.to_map[0], finished_sub(s, FetchWaypointsState).result
    gate = _gate(found)
    if _again(s, system, gate):
        return Call(FetchWaypointsState(system=system), then=ExplorePhase.SAW_WAYPOINTS)
    s.gates[system] = _rec(found)
    return _links_or_done(s, ctx, system)


def _links_or_done(s: ExploreState, ctx: StepContext, system: str) -> Outcome:
    """A reached system's gate is known: its connections if built, else it is mapped with no links."""
    if not s.gates[system].built:
        s.to_map.pop(0)  # nothing to jump through
        s.systems[system].mapped = True
        return next_read(s, ctx)
    return Call(FetchJumpGateState(system=system, waypoint=s.gates[system].gate, max_age=STATIC_MAX_AGE),
                then=ExplorePhase.SAW_GATE)


async def saw_recheck(s: ExploreState, ctx: StepContext) -> Outcome:
    found = finished_sub(s, FetchWaypointState).result
    system = system_of(found.symbol)
    s.gates[system].built = not found.isUnderConstruction
    if s.neighbour_todo:  # `next_read` takes neighbours first
        s.neighbour_todo.pop(0)
        return next_read(s, ctx)
    return _links_or_done(s, ctx, system)


async def saw_gate(s: ExploreState, ctx: StepContext) -> Outcome:
    system = s.to_map.pop(0)
    links = {system_of(g): g for g in finished_sub(s, FetchJumpGateState).result.connections}
    s.gates[system].links = links
    s.systems[system].mapped = True
    s.neighbour_todo += [other for other in links if other not in s.neighbour_todo
                         and (other not in s.gates or s.gates[other].built is None)]
    return next_read(s, ctx)


async def saw_neighbour(s: ExploreState, ctx: StepContext) -> Outcome:
    system, found = s.neighbour_todo[0], finished_sub(s, FetchWaypointsState).result
    gate = _gate(found)
    if _again(s, system, gate):
        return Call(FetchWaypointsState(system=system), then=ExplorePhase.SAW_NEIGHBOUR)
    s.neighbour_todo.pop(0)
    s.gates[system] = _rec(found)
    return next_read(s, ctx)
