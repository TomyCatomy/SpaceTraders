"""TravelTo replanning after a resume or a failed hop; leases and crash safety."""
import asyncio

import pytest
from support.travel import SHIP, WAYPOINTS, market, travel, world

from actors.navigate import NavigateState
from actors.travel import MAX_HOP_FAILURES, TravelPhase
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.leases import LeaseConflict
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


async def test_resume_between_hops_rereads_the_ship_and_continues():
    server, store = world(), StateStore.in_memory()
    reference, _ = await run_actor(world(), StateStore.in_memory(), travel())
    # Saved between hops: the first hop is done (ship refuelled at B2) and the process restarted.
    server.ships["SHIP-1"].location = "X1-TEST-B2"
    state = travel(phase=TravelPhase.HOP)
    state.system, state.coords, state.speed, state.fuel_capacity = "X1-TEST", reference.coords, 30, 100
    state.marketplaces, state.fuel_stations, state.markets_read = reference.marketplaces, reference.fuel_stations, True
    state.origin, state.hops, state.cursor = "X1-TEST-A1", reference.hops, 1
    state.location, state.nav_status, state.fuel = "X1-TEST-B2", "DOCKED", 100
    store.save(state)
    final, _ = await run_actor(server, store, actor_id=state.actor_id)
    assert final.status is Status.DONE and final.replans == 0
    assert server.calls == ["GET " + SHIP, "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate",
                            "POST " + SHIP + "/dock"]


async def test_off_route_ship_is_replanned():
    server, store = world(), StateStore.in_memory()
    reference, _ = await run_actor(world(), StateStore.in_memory(), travel())
    # The state says "at A1, about to fly to B2", but the ship is really at N3 with 80 fuel left.
    server.ships["SHIP-1"].location, server.ships["SHIP-1"].fuel = "X1-TEST-N3", 80
    state = travel(phase=TravelPhase.HOP)
    state.system, state.coords, state.speed, state.fuel_capacity = "X1-TEST", reference.coords, 30, 100
    state.marketplaces, state.fuel_stations, state.markets_read = reference.marketplaces, reference.fuel_stations, True
    state.origin, state.hops, state.location, state.nav_status, state.fuel = (
        "X1-TEST-A1", reference.hops, "X1-TEST-A1", "DOCKED", 100)
    store.save(state)
    final, _ = await run_actor(server, store, actor_id=state.actor_id)
    assert final.status is Status.DONE and final.replans == 1
    assert final.origin == "X1-TEST-N3" and [h.waypoint for h in final.hops] == ["X1-TEST-D4"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-D4", 10)  # just D4's escape reserve


def drain_fuel_on_navigate(server: FakeServer, fuel: int = 10, times: int = 1) -> FakeServer:
    """Something else burns the ship's fuel just before its next `times` navigate requests (e.g. a stale plan)."""
    left = [times]

    def hook(call: str) -> None:
        if call == "POST " + SHIP + "/navigate" and left[0] > 0:
            left[0] -= 1
            server.ships["SHIP-1"].fuel = fuel
    server.on_request = hook
    return server


async def test_hop_short_of_fuel_is_replanned_with_a_fuel_stop():
    server = drain_fuel_on_navigate(world())
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-B2"))
    assert final.status is Status.DONE, final.last_error
    assert final.hop_failures == 1 and final.replans == 1 and final.sub is None
    assert final.origin == "X1-TEST-A1" and [(h.waypoint, h.refuel) for h in final.hops] == [
        ("X1-TEST-A1", True), ("X1-TEST-B2", False)]
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, market("B2"),  # B2 sells fuel: no reserve needed
                            "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate",  # 4203: the hop fails at once
                            "GET " + SHIP, market("N3"), market("A1"), market("G6"),  # replan: ship, other markets
                            "POST " + SHIP + "/dock", "POST " + SHIP + "/refuel", "POST " + SHIP + "/orbit",
                            "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-B2", 100 - 67)


async def test_trip_gives_up_after_repeated_hop_failures():
    server = drain_fuel_on_navigate(world(), times=10)
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-B2"))
    assert final.status is Status.FAILED and final.hop_failures == MAX_HOP_FAILURES
    assert "ChildFailed" in final.last_error and "4203" in final.last_error
    assert server.calls.count("POST " + SHIP + "/navigate") == MAX_HOP_FAILURES + 1


async def test_hop_failing_permanently_for_another_reason_fails_the_trip():
    server = world(fuel=30)

    def hook(call: str) -> None:  # A1 refuses to sell: 4601, permanent, and replanning cannot fix it
        if call == "POST " + SHIP + "/refuel":
            server.waypoints["X1-TEST-A1"].sells_fuel = False
    server.on_request = hook
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.FAILED and final.hop_failures == 0
    assert final.sub.error_code == 4601 and final.sub.failed_permanently
    assert "POST " + SHIP + "/navigate" not in server.calls


def broke_world():
    server = world(fuel=30)
    server.credits = 0  # every refuel is refused: 4600
    return server


async def test_an_unaffordable_refuel_does_not_fail_the_trip():
    server = broke_world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE and final.broke, final.last_error
    assert server.snapshot()["ships"]["SHIP-1"][1] == "X1-TEST-D4"  # by DRIFT where the tank is too low
    assert server.ships["SHIP-1"].flight_mode == "DRIFT"


async def test_a_trip_without_money_for_fuel_is_crash_safe():
    await assert_crash_safe(broke_world, travel)


async def test_replanned_trip_is_crash_safe():
    await assert_crash_safe(lambda: drain_fuel_on_navigate(world()), lambda: travel(dest="X1-TEST-B2"))


async def test_travel_holds_its_ship_for_the_whole_trip():
    server, store = world(), StateStore.in_memory()
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        trip = travel()
        supervisor.add(trip)
        with pytest.raises(LeaseConflict):
            supervisor.add(NavigateState(ship="SHIP-1", dest="X1-TEST-A1"))
        for _ in range(200):  # until the trip is inside a hop (a called NavigateTo, same ship, same lease)
            await asyncio.sleep(0)
            if supervisor.snapshot()[0].get("sub"):
                break
        assert supervisor.snapshot()[0]["sub"]["kind"] == "navigate"
        with pytest.raises(LeaseConflict):
            supervisor.add(NavigateState(ship="SHIP-1", dest="X1-TEST-A1"))
        assert (await supervisor.wait(trip.actor_id)).status is Status.DONE
        supervisor.add(NavigateState(ship="SHIP-1", dest="X1-TEST-B2"))  # released at the end


@pytest.mark.parametrize("start", ["DOCKED", "IN_ORBIT"])
async def test_travel_is_crash_safe(start):
    report = await assert_crash_safe(lambda: world(status=start), travel)
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 0


async def test_travel_with_refuel_at_start_is_crash_safe():
    report = await assert_crash_safe(lambda: world(fuel=30), travel)
    assert report.reference_calls >= 12


async def test_direct_travel_is_crash_safe():
    await assert_crash_safe(lambda: world(status="IN_ORBIT"), lambda: travel(dest="X1-TEST-N3"))
