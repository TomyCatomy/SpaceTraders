"""A read-only view of an Explore actor for HQ: claimed systems, where each probe is, which systems are read."""
from collections import defaultdict
from typing import Any

from pydantic import BaseModel

from actors.explore.graph import frontier
from actors.explore.state import ExploreState
from runtime.cache.views import FirstRead


class SystemView(BaseModel):
    system: str
    claimed_by: str
    depth: int
    reached: bool
    gate_built: bool | None
    first_read_complete: bool | None  # None: its waypoints are not cached; only meaningful once reached
    unread_markets: int | None = None
    unread_shipyards: int | None = None
    probes: list[str] = []  # the probes there now


class ProbeView(BaseModel):
    ship: str
    system: str
    role: str
    step: str
    target: str | None
    supply: int
    note: str | None


class ExploreView(BaseModel):
    actor_id: str
    status: str
    systems: list[SystemView]
    probes: list[ProbeView]
    frontier: list[str]  # unclaimed systems the claimed ones lead to
    credits: int | None
    spent: int
    bought: int
    waiting: str | None
    problems: list[str]


def explore_view(state: ExploreState, reader: Any) -> ExploreView:
    reads = reader.first_reads([r.system for r in state.systems.values() if r.reached])
    there: dict[str, list[str]] = defaultdict(list)
    for p in sorted(state.fleet.values(), key=lambda p: p.ship):
        if p.step.value != "TRAVELLING":
            there[p.system].append(p.ship)
    return ExploreView(
        actor_id=state.actor_id, status=state.status.value,
        systems=[_system(state, rec, reads.get(rec.system) if rec.reached else None, there.get(rec.system, []))
                 for rec in state.systems.values()],
        probes=[ProbeView(ship=p.ship, system=p.system, role=p.role, step=p.step.value, target=p.target,
                          supply=p.supply, note=p.note) for p in sorted(state.fleet.values(), key=lambda p: p.ship)],
        frontier=frontier(state), credits=state.credits, spent=state.spent, bought=state.bought,
        waiting=state.waiting, problems=state.problems)


def _system(state: ExploreState, rec, read: FirstRead | None, probes: list[str]) -> SystemView:
    gate = state.gates.get(rec.system)
    return SystemView(system=rec.system, claimed_by=rec.claimed_by, depth=rec.depth, reached=rec.reached,
                      gate_built=None if gate is None else gate.built,
                      first_read_complete=None if read is None else read.complete,
                      unread_markets=None if read is None else len(read.unread_markets),
                      unread_shipyards=None if read is None else len(read.unread_shipyards),
                      probes=probes)
