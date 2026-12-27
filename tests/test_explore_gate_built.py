"""A home gate completed after the cache was filled: explore reads it fresh, and rechecks gates under construction."""
from datetime import timedelta

import pytest
from support.explore import A, H, U, chain, explore, gate, market, sql_cache

from actors.explore.mapping import RECHECK, recheck
from actors.explore.state import ExploreState, GateRec, SystemRec
from actors.fetch import FetchWaypointsState, FetchWaypointState
from harness.crash import assert_crash_safe, run_actor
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
    recheck(state, now + RECHECK - timedelta(seconds=1))
    assert not state.to_map and not state.neighbour_todo
    recheck(state, now + RECHECK)
    assert RECHECK == timedelta(hours=4)
    assert state.to_map == [H] and state.neighbour_todo == [U]


def _known_building(*systems: str) -> ExploreState:
    """An exploration that saw the gates of `systems` under construction, about to look at U's again."""
    return ExploreState(probes=["P1"], keep_scouting=False, handover=False, neighbour_todo=[U],
                        gates={system: GateRec(gate=gate(system), built=False, markets=1) for system in systems})


def _reads(server, system: str) -> list[str]:
    return [call for call in server.calls if call.startswith(f"GET /systems/{system}/waypoints")]


@pytest.mark.parametrize("completed", [False, True])
async def test_a_known_gate_is_looked_at_by_itself(completed):
    server = chain()
    if completed:
        server.waypoints[gate(U)].materials = {}

    final, store = await explore(server, _known_building(U))

    assert final.gates[U].built is completed and (U in final.systems) is completed
    look = f"GET /systems/{U}/waypoints/{gate(U)}"
    assert _reads(server, U)[0] == look
    if not completed:
        assert _reads(server, U) == [look]


async def test_a_known_gate_of_a_reached_system_found_built_has_its_connections_read():
    server = chain()

    final, _ = await explore(server, _known_building(H))

    assert final.gates[H].built is True and final.gates[H].links == {A: gate(A), U: gate(U)} and A in final.systems
    assert f"GET /systems/{H}/waypoints/{gate(H)}/jump-gate" in server.calls


async def test_the_look_updates_the_waypoint_in_the_cached_list():
    server, store = chain(), StateStore.in_memory()
    await run_actor(server, store, FetchWaypointsState(system=U), cache=sql_cache)
    server.waypoints[gate(U)].materials = {}

    await run_actor(server, store, FetchWaypointState(system=U, waypoint=gate(U)), cache=sql_cache)

    cached = sql_cache(store).reader.waypoints(U).value
    assert [w.symbol for w in cached] == [market(U), gate(U)]
    assert next(w for w in cached if w.symbol == gate(U)).isUnderConstruction is False


@pytest.mark.slow
async def test_looking_at_known_gates_is_crash_safe():
    report = await assert_crash_safe(chain, lambda: _known_building(H, U), cache=sql_cache)

    assert report.reference_calls > 5
