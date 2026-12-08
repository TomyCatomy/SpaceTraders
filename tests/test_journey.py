"""TravelTo to another system (allow_jump): a Journey to our gate, a jump, and on in the destination's system."""
from support.jump import FAR_GATE, G1, G2, M1, M2, gate_cache, two_systems

from actors.travel import JourneyState, TravelState
from harness.crash import assert_crash_safe, run_actor
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore


def travel(dest: str = M1, **kwargs) -> TravelState:
    return TravelState(ship="SHIP-1", dest=dest, allow_jump=True, **kwargs)


async def test_travel_to_another_system_jumps_through_the_gates():
    server = two_systems()
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE, final.last_error
    assert server.snapshot()["ships"]["SHIP-1"][:2] == ("DOCKED", M1)
    assert [f[1] for f in server.flights] == [G1, M1] and server.jumps == [("SHIP-1", G1, G2)]
    assert (final.system, final.location, final.nav_status) == ("X1-NB", M1, "DOCKED")
    assert final.fuel == server.ships["SHIP-1"].fuel and server.credits == 95_000
    assert "GET /systems/X1-NB/waypoints" in server.calls  # the new system read through the fetch actors


async def test_without_allow_jump_another_system_is_no_route():
    final, calls = await run_actor(two_systems(), StateStore.in_memory(), TravelState(ship="SHIP-1", dest=M1))
    assert final.status is Status.FAILED and "allow_jump" in final.last_error and calls == 1


async def test_a_system_our_gate_does_not_reach_is_no_route():
    final, _ = await run_actor(two_systems(), StateStore.in_memory(), travel(dest="X1-ELSE-W1"))
    assert final.status is Status.FAILED and "does not connect to X1-ELSE" in final.last_error


async def test_a_gate_still_being_built_fails_the_jump_and_the_trip():
    server = two_systems()
    server.add_waypoint("X1-FAR-W1", 10, 0)
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-FAR-W1"))
    assert final.status is Status.FAILED and server.jumps == [] and server.credits == 100_000
    assert server.ships["SHIP-1"].location == G1 and FAR_GATE in server.waypoints


async def test_a_journey_alone_reads_the_ship_and_can_stay_in_orbit():
    server = two_systems()
    state = JourneyState(ship="SHIP-1", dest=G2, dock=False)
    final, _ = await run_actor(server, StateStore.in_memory(), state)
    assert final.status is Status.DONE, final.last_error
    assert server.snapshot()["ships"]["SHIP-1"][:2] == ("IN_ORBIT", G2) and final.antimatter == 5000
    assert final.legs == [("travel", G1), ("jump", G2), ("travel", G2)]


async def test_a_journey_inside_the_ship_system_is_one_trip():
    server = two_systems()
    final, _ = await run_actor(server, StateStore.in_memory(), JourneyState(ship="SHIP-1", dest="X1-TEST-B1"))
    assert final.status is Status.DONE and final.legs == [("travel", "X1-TEST-B1")] and server.jumps == []


async def test_travel_through_the_gates_is_crash_safe():
    report = await assert_crash_safe(two_systems, travel)
    assert report.reference_calls > 8


async def test_travel_through_the_gates_with_a_cache_is_crash_safe():
    def cache(store: StateStore) -> SqlFetchCache:
        return gate_cache(store)

    await assert_crash_safe(two_systems, lambda: travel(dest=M2), cache=cache)
