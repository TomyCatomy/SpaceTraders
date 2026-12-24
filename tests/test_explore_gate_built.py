"""A home gate completed after the cache was filled: explore reads it fresh, and rechecks gates under construction."""
from support.explore import A, H, U, chain, explore, gate, sql_cache

from actors.explore.mapping import RECHECK, recheck
from actors.explore.state import ExploreState, GateRec, SystemRec
from actors.fetch import FetchWaypointsState
from harness.crash import run_actor
from runtime.clock import FakeClock
from runtime.store import StateStore


async def test_a_gate_the_cache_shows_under_construction_is_read_again():
    server, store = chain(), StateStore.in_memory()
    server.waypoints[gate(H)].materials = {"FAB_MATS": (10, 0)}
    await run_actor(server, store, FetchWaypointsState(system=H), cache=sql_cache)
    server.waypoints[gate(H)].materials = {"FAB_MATS": (10, 10)}  # completed since

    final, _ = await explore(server, ExploreState(probes=["P1"], keep_scouting=False, handover=False), store)

    assert final.gates[H].built is True and A in final.systems


def test_gates_under_construction_are_queued_again_in_time():
    now = FakeClock().now()
    state = ExploreState(probes=["P1"], systems={H: SystemRec(system=H, claimed_by="P1", depth=0, reached=True)},
                         gates={H: GateRec(gate=gate(H), built=False), U: GateRec(gate=gate(U), built=False),
                                A: GateRec(gate=gate(A), built=True)})
    recheck(state, now)
    assert not state.to_map and not state.neighbour_todo
    recheck(state, now + RECHECK)
    assert state.to_map == [H] and state.neighbour_todo == [U]
