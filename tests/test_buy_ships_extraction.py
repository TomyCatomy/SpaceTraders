"""BuyShips for the extraction side quest: a mining drone and a surveyor at one shipyard, a siphon drone at another,
bought where probes are parked, so the presence ship never moves."""
from support.buy_ships import A1, MINER, SURVEYOR, SURVEYOR_SPEC, SYSTEM, Y1, new_ships, sql_cache, world

from actors.buy_ships import BuyShipsState
from harness.crash import assert_crash_safe, run_actor
from runtime.state import Status
from runtime.store import StateStore

SIPHON, Y3 = "SHIP_SIPHON_DRONE", "X1-TEST-Y3"
SIPHON_SPEC = dict(mounts=("MOUNT_GAS_SIPHON_I",), modules=("MODULE_CARGO_HOLD_I", "MODULE_GAS_PROCESSOR_I"))


def parked_world():
    server = world()
    server.add_waypoint(Y3, -40, 30)
    server.add_shipyard(Y3, SIPHON, price=40_000, **SIPHON_SPEC)
    for probe, yard in (("PROBE-Y1", Y1), ("PROBE-Y3", Y3)):
        server.add_ship(probe, yard, role="SATELLITE", frame="FRAME_PROBE", fuel=0, fuel_capacity=0, cargo_capacity=0)
    return server


def order() -> BuyShipsState:
    return BuyShipsState(order={MINER: 1, SIPHON: 1, SURVEYOR: 1}, ship="SHIP-1", system=SYSTEM, fleet_target=True)


async def test_the_three_extraction_ships_are_bought_where_probes_are_parked():
    server = parked_world()
    final, _ = await run_actor(server, StateStore.in_memory(), order())
    assert final.status is Status.DONE, final.last_error
    assert sorted((b.ship_type, b.shipyard) for b in final.bought) == [(MINER, Y1), (SIPHON, Y3), (SURVEYOR, Y1)]
    assert sorted(role for role, _, _ in new_ships(server).values()) == ["EXCAVATOR", "EXCAVATOR", "SURVEYOR"]
    assert server.ships["SHIP-1"].location == A1 and not any("/navigate" in c for c in server.calls)
    assert SURVEYOR_SPEC["mounts"] == ("MOUNT_SURVEYOR_I",)


async def test_buying_them_is_crash_safe():
    report = await assert_crash_safe(parked_world, order, cache=sql_cache)
    assert report.scenarios == 2 * report.reference_calls
