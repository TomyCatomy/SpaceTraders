"""TravelTo with FUEL carried in the hold."""
from support.travel import SHIP, line_world, market, travel

from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.state import Status
from runtime.store import StateStore


def cargo_hops(final) -> list[tuple]:
    return [(h.waypoint.removeprefix("X1-TEST-"), h.refuel, h.buy_fuel, h.cargo_refuel) for h in final.hops]


async def test_cargo_fuel_trip_flies_straight_and_arrives_full():
    server = line_world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-L4"))
    assert final.status is Status.DONE, final.last_error
    assert cargo_hops(final) == [("A1", False, 9, 0), ("W1", False, 0, 2), ("W2", False, 0, 3), ("L4", False, 0, 4)]
    assert server.calls[2:] == [
        market("T5"), market("A1"),  # planning: every market, nearest L4 first
        market("A1"), "POST " + SHIP + "/purchase",  # FUEL's trade volume (180) covers the 9 units at once
        "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock", "POST " + SHIP + "/refuel",
        "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock", "POST " + SHIP + "/refuel",
        "POST " + SHIP + "/orbit", "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock", "POST " + SHIP + "/refuel"]
    snap = server.snapshot()
    assert snap["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-L4", 400) and snap["cargo"]["SHIP-1"] == []
    assert snap["credits"] == 100_000 - 9 * server.fuel_price
    assert final.cargo_fuel == 0 and final.cargo_room == 40


async def test_cargo_fuel_buys_in_trade_volume_steps():
    server = line_world()
    server.fuel_volume = 4
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-L4"))
    assert final.status is Status.DONE, final.last_error
    assert server.calls.count("POST " + SHIP + "/purchase") == 3  # 4 + 4 + 1
    assert server.snapshot()["cargo"]["SHIP-1"] == []


async def test_cargo_fuel_partial_fit_uses_a_station_for_the_rest():
    server = line_world(cargo={"IRON_ORE": 37})  # room for 3 FUEL
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-L4", keep_escape_fuel=False))
    assert final.status is Status.DONE, final.last_error
    assert cargo_hops(final) == [("A1", False, 3, 0), ("W1", False, 0, 3), ("T5", True, 0, 0), ("L4", False, 0, 0)]
    snap = server.snapshot()
    assert snap["cargo"]["SHIP-1"] == [("IRON_ORE", 37)] and snap["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-L4", 77)


async def test_partial_cargo_fuel_keeps_the_escape_reserve():
    # L4 is 323 from fuel (T5). The 3 units go into the tank on arrival instead (77 + 300), and since the tank alone
    # cannot reach T5 from W1, the first leg drifts (300 units: less drifting than W1 -> T5).
    server = line_world(cargo={"IRON_ORE": 37})
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-L4"))
    assert final.status is Status.DONE, final.last_error
    assert cargo_hops(final) == [("A1", False, 3, 0), ("W1", False, 0, 0), ("T5", True, 0, 0), ("L4", False, 0, 3)]
    assert [h.mode for h in final.hops] == ["CRUISE", "DRIFT", "CRUISE", "CRUISE"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-L4", 377)


async def test_full_hold_cannot_carry_fuel_and_drifts():
    server = line_world(cargo={"IRON_ORE": 40})
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-L4"))
    assert final.status is Status.DONE, final.last_error
    assert "DRIFT" in [h.mode for h in final.hops] and not any(h.buy_fuel for h in final.hops)
    assert "POST " + SHIP + "/purchase" not in server.calls


async def test_cargo_fuel_can_be_turned_off():
    server = line_world()
    final, _ = await run_actor(server, StateStore.in_memory(), travel(dest="X1-TEST-L4", use_cargo_fuel=False))
    assert final.status is Status.DONE, final.last_error
    assert "DRIFT" in [h.mode for h in final.hops] and "POST " + SHIP + "/purchase" not in server.calls


async def test_cargo_fuel_trip_is_crash_safe():
    report = await assert_crash_safe(line_world, lambda: travel(dest="X1-TEST-L4"))
    assert report.reference_calls >= 18


async def test_cargo_fuel_trip_with_small_purchases_is_crash_safe():
    def world_() -> FakeServer:
        server = line_world()
        server.fuel_volume = 4
        return server
    await assert_crash_safe(world_, lambda: travel(dest="X1-TEST-L4"))
