"""TravelTo with BURN allowed: the flight mode is set, fuel and cargo FUEL add up, and it is crash-safe."""
from support.travel import SHIP, travel, world

from actors.routing import travel_seconds
from harness.crash import assert_crash_safe, run_actor
from runtime.state import Status
from runtime.store import StateStore


def big_tank():
    return world(fuel=400, capacity=400)


def small_tank():
    """A 200 tank: burning A1 -> D4 (140 apart) takes 280, so the trip burns in legs with fuel in between."""
    return world(fuel=200, capacity=200)


async def test_burn_hop_sets_the_mode_and_spends_twice_the_fuel():
    server = big_tank()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(allow_burn=True))
    assert final.status is Status.DONE, final.last_error
    assert [(h.waypoint, h.mode, h.fuel) for h in final.hops] == [("X1-TEST-D4", "BURN", 280)]
    assert final.planned_seconds == travel_seconds(140, 30, "BURN")
    assert server.calls.count("PATCH " + SHIP + "/nav") == 1  # into BURN
    assert server.snapshot()["flight_modes"]["SHIP-1"] == "BURN"
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-D4", 120)  # D4's escape reserve is 10


async def test_without_allow_burn_the_trip_cruises():
    server = big_tank()
    final, _ = await run_actor(server, StateStore.in_memory(), travel())
    assert final.status is Status.DONE, final.last_error
    assert [(h.waypoint, h.mode) for h in final.hops] == [("X1-TEST-D4", "CRUISE")]
    assert "PATCH " + SHIP + "/nav" not in server.calls
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-D4", 260)


async def test_a_burn_hop_beyond_the_tank_burns_in_legs_and_beats_cruise():
    server = small_tank()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(allow_burn=True))
    assert final.status is Status.DONE, final.last_error
    # Buy FUEL at A1, burn to N3 (on the line, no fuel sold) and move a unit into the tank, burn on, top up.
    assert [(h.waypoint, h.mode, h.fuel, h.buy_fuel, h.cargo_refuel) for h in final.hops] == [
        ("X1-TEST-A1", "CRUISE", 0, 2, 0), ("X1-TEST-N3", "BURN", 140, 0, 1), ("X1-TEST-D4", "BURN", 140, 0, 1)]
    assert final.planned_seconds == 2 * travel_seconds(70, 30, "BURN") < travel_seconds(140, 30, "CRUISE")
    ship = server.ships["SHIP-1"]
    assert (ship.status, ship.location) == ("DOCKED", "X1-TEST-D4")
    assert ship.fuel == final.arrival_fuel >= 10  # the plan's fuel is what the server spent; the reserve kept
    assert ship.cargo.get("FUEL", 0) == final.cargo_fuel  # cargo FUEL accounted hop by hop


async def test_burn_trip_is_crash_safe():
    await assert_crash_safe(big_tank, lambda: travel(allow_burn=True))


async def test_burn_trip_with_fuel_stops_is_crash_safe():
    report = await assert_crash_safe(small_tank, lambda: travel(allow_burn=True))
    assert report.reference_calls >= 10
