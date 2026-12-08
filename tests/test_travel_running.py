"""TravelTo on the way: stranded ships, probes, paging, flights already under way."""
import httpx
from support.travel import GATHER, SHIP, WAYPOINTS, travel, world

from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.state import Status
from runtime.store import StateStore


def stranded() -> FakeServer:
    """The live incident in miniature: the ship sits at E5 with 5 fuel, 375 from the nearest fuel (B2)."""
    server = world()
    server.ships["SHIP-1"].location, server.ships["SHIP-1"].fuel = "X1-TEST-E5", 5
    return server


async def test_stranded_ship_drifts_to_fuel_and_cruises_on():
    server = stranded()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-A1"))
    assert final.status is Status.DONE, final.last_error
    # Drifting to B2 (375) and cruising on beats drifting the 400 to A1 directly: least DRIFT time first.
    assert [(h.waypoint, h.refuel, h.mode) for h in final.hops] == [("X1-TEST-B2", True, "DRIFT"),
                                                                     ("X1-TEST-A1", False, "CRUISE")]
    assert server.calls.count("PATCH " + SHIP + "/nav") == 2  # DRIFT, then CRUISE again
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-A1", 100 - 67)  # refuelled at B2
    assert server.snapshot()["flight_modes"]["SHIP-1"] == "CRUISE"


async def test_stranded_drift_trip_is_crash_safe():
    report = await assert_crash_safe(stranded, lambda: travel(dest="X1-TEST-A1"))
    assert report.reference_calls >= 10


async def test_escape_drift_trip_is_crash_safe():
    def no_g6() -> FakeServer:
        server = world()
        del server.waypoints["X1-TEST-G6"]
        return server
    await assert_crash_safe(no_g6, travel)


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
    server = world(fillers=30)  # 36 waypoints: 2 pages
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE
    assert len(final.coords) == 36
    assert server.calls.count("GET " + WAYPOINTS) == 2


async def test_fake_server_filters_waypoints_by_trait():
    server = world(fillers=30)
    markets = await make_api(server.transport()).systems.list_waypoints("X1-TEST", traits="MARKETPLACE", limit=20)
    assert sorted(w.symbol for w in markets) == ["X1-TEST-A1", "X1-TEST-B2", "X1-TEST-G6", "X1-TEST-N3"]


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
