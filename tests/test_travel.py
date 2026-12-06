import asyncio

import httpx
import pytest

from actors.navigate import NavigateState
from actors.routing import Hop, travel_seconds
from actors.travel import MAX_HOP_FAILURES, TravelPhase, TravelState
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.leases import LeaseConflict
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

SHIP = "/my/ships/SHIP-1"
WAYPOINTS = "/systems/X1-TEST/waypoints"


def world(status: str = "DOCKED", fuel: int = 100, capacity: int = 100, fillers: int = 0) -> FakeServer:
    """
    A1 (start, sells fuel) -- 140 -- D4 (destination, no market): too far for a 100 tank.
    N3 sits on the straight line but its market only imports FUEL; B2 is a detour that sells it (as an export).
    """
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 60, 30, fuel_listed_as="exports")
    server.add_waypoint("X1-TEST-N3", 70, 0, sells_fuel=False, marketplace=True)
    server.add_waypoint("X1-TEST-D4", 140, 0, sells_fuel=False)
    server.add_waypoint("X1-TEST-E5", 0, 400, sells_fuel=False)
    for i in range(fillers):  # far away, no market: only make the waypoint list longer
        server.add_waypoint(f"X1-TEST-F{i}", 1000 + i, 1000, sells_fuel=False)
    server.add_ship("SHIP-1", "X1-TEST-A1", status=status, fuel=fuel, fuel_capacity=capacity)
    return server


def travel(dest: str = "X1-TEST-D4", **kwargs) -> TravelState:
    return TravelState(ship="SHIP-1", dest=dest, **kwargs)


GATHER = ["GET " + SHIP, "GET " + WAYPOINTS, "GET " + WAYPOINTS + "/X1-TEST-A1/market",
          "GET " + WAYPOINTS + "/X1-TEST-B2/market", "GET " + WAYPOINTS + "/X1-TEST-N3/market"]


async def test_multi_hop_trip_refuels_where_fuel_is_sold():
    server = world()
    final, calls = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE, final.last_error
    assert final.fuel_stations == ["X1-TEST-A1", "X1-TEST-B2"]  # N3 only imports FUEL
    assert final.hops == [Hop(waypoint="X1-TEST-B2", refuel=True, fuel=67, seconds=travel_seconds(67.08, 30)),
                          Hop(waypoint="X1-TEST-D4", fuel=85, seconds=travel_seconds(85.44, 30))]
    assert final.cursor == 2 and final.sub is None
    assert server.calls == GATHER + [
        "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock", "POST " + SHIP + "/refuel",
        "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-D4", 100 - 85)
    assert calls == len(server.calls)


async def test_flight_time_matches_the_plan():
    server = world()
    start = server.clock.now()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dock=False))
    elapsed = (server.clock.now() - start).total_seconds()
    assert final.planned_seconds == sum(h.seconds for h in final.hops)
    assert final.planned_seconds <= elapsed <= final.planned_seconds + 2 * 1.5  # plus the wait margin per hop
    assert server.calls[-1] == "POST " + SHIP + "/navigate"  # dock=False: stays in orbit at the destination
    assert server.snapshot()["ships"]["SHIP-1"][0] == "IN_ORBIT"


async def test_in_range_destination_needs_no_markets():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-N3", dock=False))
    assert final.status is Status.DONE
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, "POST " + SHIP + "/orbit",
                            "POST " + SHIP + "/navigate"]


async def test_refuels_before_leaving_when_the_tank_is_low():
    server = world(fuel=30)
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE, final.last_error
    assert [h.waypoint for h in final.hops][:2] == ["X1-TEST-A1", "X1-TEST-B2"] and final.hops[0].refuel
    assert server.calls[len(GATHER)] == "POST " + SHIP + "/refuel"  # already docked at A1: no dock call
    assert server.snapshot()["ships"]["SHIP-1"][1] == "X1-TEST-D4"


async def test_unreachable_destination_fails_permanently_without_moving():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-E5"))
    assert final.status is Status.FAILED
    assert "NoRouteError" in final.last_error and final.failures == 1
    assert server.calls == GATHER  # no retries, no movement


async def test_unknown_or_foreign_destination_fails_permanently():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-ZZ"))
    assert final.status is Status.FAILED and "not a waypoint" in final.last_error
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-OTHER-A1"))
    assert final.status is Status.FAILED and "not in the ship's system" in final.last_error


async def test_probe_flies_direct_without_fuel():
    server = world(fuel=0, capacity=0)
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-E5"))
    assert final.status is Status.DONE, final.last_error
    assert [h.waypoint for h in final.hops] == ["X1-TEST-E5"]
    assert not any("market" in c or "refuel" in c for c in server.calls)
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-E5", 0)


async def test_already_there_just_docks():
    server = world(status="IN_ORBIT")
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-A1"))
    assert final.status is Status.DONE
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, "POST " + SHIP + "/dock"]


async def test_waypoint_list_is_paged_twenty_at_a_time():
    server = world(fillers=30)  # 35 waypoints: 2 pages
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE
    assert len(final.coords) == 35
    assert server.calls.count("GET " + WAYPOINTS) == 2


async def test_fake_server_filters_waypoints_by_trait():
    server = world(fillers=30)
    markets = await make_api(server.transport()).systems.list_waypoints("X1-TEST", traits="MARKETPLACE", limit=20)
    assert sorted(w.symbol for w in markets) == ["X1-TEST-A1", "X1-TEST-B2", "X1-TEST-N3"]


async def test_starting_in_transit_gathers_during_the_flight_then_continues():
    server = world(status="IN_ORBIT")
    server.handle(httpx.Request("POST", "https://fake.test/v2" + SHIP + "/navigate",
                                json={"waypointSymbol": "X1-TEST-B2"}))  # 67 fuel: 33 left on arrival
    server.calls.clear()
    arrival = server.ships["SHIP-1"].arrival
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE, final.last_error
    assert final.origin == "X1-TEST-B2"  # planned from where it was going
    assert [(h.waypoint, h.refuel) for h in final.hops] == [("X1-TEST-B2", True), ("X1-TEST-D4", False)]
    assert server.calls == GATHER + ["POST " + SHIP + "/dock", "POST " + SHIP + "/refuel", "POST " + SHIP + "/orbit",
                                     "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-D4", 15)
    assert server.clock.now() > arrival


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
    # The state says "at A1, about to fly to B2", but the ship is really at N3 with 70 fuel left.
    server.ships["SHIP-1"].location, server.ships["SHIP-1"].fuel = "X1-TEST-N3", 70
    state = travel(phase=TravelPhase.HOP)
    state.system, state.coords, state.speed, state.fuel_capacity = "X1-TEST", reference.coords, 30, 100
    state.marketplaces, state.fuel_stations, state.markets_read = reference.marketplaces, reference.fuel_stations, True
    state.origin, state.hops, state.location, state.nav_status, state.fuel = (
        "X1-TEST-A1", reference.hops, "X1-TEST-A1", "DOCKED", 100)
    store.save(state)
    final, _ = await run_actor(server, store, actor_id=state.actor_id)
    assert final.status is Status.DONE and final.replans == 1
    assert final.origin == "X1-TEST-N3" and [h.waypoint for h in final.hops] == ["X1-TEST-D4"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-D4", 0)


# --- failed hops ---------------------------------------------------------------------------------------------------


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
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, "POST " + SHIP + "/orbit",
                            "POST " + SHIP + "/navigate",  # 4203: the hop fails at once
                            "GET " + SHIP, *GATHER[2:],  # replan: re-read the ship, then the markets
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
    server.credits = 0  # the refuel at A1 is refused: 4600, permanent, and replanning cannot fix it
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.FAILED and final.hop_failures == 0
    assert final.sub.error_code == 4600 and final.sub.failed_permanently
    assert "POST " + SHIP + "/navigate" not in server.calls


async def test_replanned_trip_is_crash_safe():
    await assert_crash_safe(lambda: drain_fuel_on_navigate(world()), lambda: travel(dest="X1-TEST-B2"))


# --- leases ------------------------------------------------------------------------------------------------------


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


# --- crash replay ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("start", ["DOCKED", "IN_ORBIT"])
async def test_travel_is_crash_safe(start):
    report = await assert_crash_safe(lambda: world(status=start), travel)
    assert report.scenarios == 2 * report.reference_calls > 0


async def test_travel_with_refuel_at_start_is_crash_safe():
    report = await assert_crash_safe(lambda: world(fuel=30), travel)
    assert report.reference_calls >= 12


async def test_direct_travel_is_crash_safe():
    await assert_crash_safe(lambda: world(status="IN_ORBIT"), lambda: travel(dest="X1-TEST-N3"))
