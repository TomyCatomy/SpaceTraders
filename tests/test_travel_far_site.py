"""TravelTo to a site farther from fuel than the tank: FUEL kept in the hold, or a DRIFT reserve."""
from support.far_site import A1, FAR, LOST, far_world

from actors.travel import TravelState
from harness.crash import assert_crash_safe, run_actor
from runtime.state import Status
from runtime.store import StateStore


def trip(ship: str = "M1", dest: str = FAR, **kwargs) -> TravelState:
    return TravelState(ship=ship, dest=dest, dock=False, **kwargs)


async def test_the_drone_reaches_the_far_site_keeping_the_escape_fuel_in_the_hold():
    server = far_world()
    final, _ = await run_actor(server, StateStore.in_memory(), trip())
    assert final.status is Status.DONE, final.last_error
    assert (final.escape, final.escape_cargo) == ("CARGO_FUEL", 2)
    snap = server.snapshot()
    assert snap["ships"]["M1"] == ("DOCKED", FAR, 80)  # docked for the top-up from the hold
    assert snap["cargo"]["M1"] == [("FUEL", 2)]
    assert not any(c.endswith(("/purchase", "/refuel")) and "/systems/" in c for c in server.calls)


async def test_the_kept_fuel_brings_it_back():
    server = far_world()
    await run_actor(server, StateStore.in_memory(), trip())
    final, _ = await run_actor(server, StateStore.in_memory(), trip(dest=A1))
    assert final.status is Status.DONE, final.last_error
    assert final.hops[-1].mode == "CRUISE" and all(h.mode == "CRUISE" for h in final.hops)
    snap = server.snapshot()
    assert snap["ships"]["M1"][1] == A1 and snap["cargo"]["M1"] == []


async def test_without_a_hold_the_surveyor_needs_drift_escape():
    server = far_world()
    final, _ = await run_actor(server, StateStore.in_memory(), trip("SV"))
    assert final.status is Status.FAILED and "drift_escape=True" in final.last_error
    final, _ = await run_actor(server, StateStore.in_memory(), trip("SV", drift_escape=True))
    assert final.status is Status.DONE, final.last_error
    assert final.escape == "DRIFT" and any(h.mode == "DRIFT" for h in final.hops)
    _, where, fuel = server.snapshot()["ships"]["SV"]
    assert where == FAR and fuel >= 1
    assert final.planned_seconds > 1000  # the cost of drifting shows in the plan


async def test_drifting_out_of_the_far_site():
    server = far_world()
    await run_actor(server, StateStore.in_memory(), trip("SV", drift_escape=True))
    final, _ = await run_actor(server, StateStore.in_memory(), trip("SV", dest=A1))
    assert final.status is Status.DONE, final.last_error
    assert server.snapshot()["ships"]["SV"][1] == A1


async def test_a_site_nothing_reaches_in_cruise_still_fails_without_drift():
    final, _ = await run_actor(far_world(), StateStore.in_memory(), trip(dest=LOST))
    assert final.status is Status.FAILED and "LOST" in final.last_error


async def test_far_trips_are_crash_safe():
    await assert_crash_safe(far_world, trip)
    await assert_crash_safe(far_world, lambda: trip("SV", drift_escape=True))
