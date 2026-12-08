"""TravelTo planning: hops, refuel stops, the escape reserve and drift."""
from support.travel import GATHER, SHIP, WAYPOINTS, market, travel, world

from actors.routing import Hop, travel_seconds
from harness.crash import run_actor
from runtime.state import Status
from runtime.store import StateStore


async def test_multi_hop_trip_refuels_where_fuel_is_sold():
    server = world()
    final, calls = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE, final.last_error
    assert final.fuel_stations == ["X1-TEST-G6", "X1-TEST-B2", "X1-TEST-A1"]  # N3 only imports FUEL
    assert final.arrival_fuel == 15  # D4's escape reserve is 10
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


async def test_in_range_destination_without_the_reserve_needs_no_markets():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-N3", dock=False,
                                                                       keep_escape_fuel=False))
    assert final.status is Status.DONE
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, "POST " + SHIP + "/orbit",
                            "POST " + SHIP + "/navigate"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("IN_ORBIT", "X1-TEST-N3", 30)  # 32 from fuel: stranded


async def test_destination_selling_fuel_reads_only_its_own_market():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-B2", dock=False))
    assert final.status is Status.DONE
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, market("B2"), "POST " + SHIP + "/orbit",
                            "POST " + SHIP + "/navigate"]


async def test_reads_markets_nearest_the_destination_until_fuel_is_in_reach():
    server = world(fuel=200, capacity=200)  # arrives at N3 with 130; B2 (32 from N3) sells fuel
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-N3", dock=False))
    assert final.status is Status.DONE
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, market("N3"), market("B2"), "POST " + SHIP + "/orbit",
                            "POST " + SHIP + "/navigate"]
    assert final.arrival_fuel == 130 and not final.markets_read and final.market_cursor == 2


async def test_escape_reserve_forces_an_earlier_refuel():
    # Direct, the ship would reach N3 with 30 fuel, 2 short of the 32 to B2, the nearest fuel: it refuels there first.
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-N3"))
    assert final.status is Status.DONE, final.last_error
    assert [(h.waypoint, h.refuel, h.mode) for h in final.hops] == [("X1-TEST-B2", True, "CRUISE"),
                                                                     ("X1-TEST-N3", False, "CRUISE")]
    assert server.calls[:6] == ["GET " + SHIP, "GET " + WAYPOINTS, market("N3"), market("B2"), market("A1"),
                                market("G6")]  # none within 30 of N3 sells fuel: read them all
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-N3", 100 - 32)


async def test_escape_reserve_can_make_the_last_hop_drift():
    # Without G6, D4's nearest fuel is B2, 85 away: cruising there leaves 15. Drifting the last hop (1 fuel) keeps 99.
    server = world()
    del server.waypoints["X1-TEST-G6"]
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE, final.last_error
    assert [(h.waypoint, h.refuel, h.mode) for h in final.hops] == [("X1-TEST-B2", True, "CRUISE"),
                                                                     ("X1-TEST-D4", False, "DRIFT")]
    assert final.hops[1].seconds == travel_seconds(85.44, 30, "DRIFT")
    assert server.calls[-4:] == ["POST " + SHIP + "/orbit", "PATCH " + SHIP + "/nav", "POST " + SHIP + "/navigate",
                                 "POST " + SHIP + "/dock"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-D4", 99)
    assert server.snapshot()["flight_modes"]["SHIP-1"] == "DRIFT"  # left so; the next NavigateTo hop sets its mode


async def test_without_drift_an_unkeepable_reserve_has_no_route():
    server = world()
    del server.waypoints["X1-TEST-G6"]
    final, _ = await run_actor(server, StateStore.in_memory(), travel(allow_drift=False))
    assert final.status is Status.FAILED and "NoRouteError" in final.last_error
    assert "keeping 85 fuel" in final.last_error
    assert not any(c.startswith("POST") for c in server.calls)


async def test_refuels_before_leaving_when_the_tank_is_low():
    server = world(fuel=30)
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE, final.last_error
    assert [h.waypoint for h in final.hops][:2] == ["X1-TEST-A1", "X1-TEST-B2"] and final.hops[0].refuel
    assert server.calls[len(GATHER)] == "POST " + SHIP + "/refuel"  # already docked at A1: no dock call
    assert server.snapshot()["ships"]["SHIP-1"][1] == "X1-TEST-D4"


async def test_destination_too_far_from_fuel_fails_permanently_without_moving():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-E5"))
    assert final.status is Status.FAILED
    assert "NoRouteError" in final.last_error and final.failures == 1
    assert "375 fuel from the nearest fuel station" in final.last_error
    assert server.calls[:2] == GATHER[:2] and sorted(server.calls) == sorted(GATHER)  # no retries, no movement


async def test_one_way_trip_drifts_where_cruise_cannot_reach():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-E5", keep_escape_fuel=False))
    assert final.status is Status.DONE, final.last_error
    # Too far from fuel to cruise there: it cruises to B2 (fuel to spare, no refuel needed), the nearest waypoint to
    # E5 in reach, then drifts the rest, which drifts least (375 rather than 400 units).
    assert [(h.waypoint, h.refuel, h.mode) for h in final.hops] == [("X1-TEST-B2", False, "CRUISE"),
                                                                     ("X1-TEST-E5", False, "DRIFT")]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-E5", 100 - 67 - 1)


async def test_unreachable_without_drift_fails_permanently():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-E5", keep_escape_fuel=False,
                                                                       allow_drift=False))
    assert final.status is Status.FAILED and "out of reach" in final.last_error
