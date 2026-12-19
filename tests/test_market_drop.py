"""SellAtMarket: fly to one market and sell what the ship holds of a good, lot by lot, and record each lot."""
import pytest

from actors.market_drop import SellAtMarketState
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.state import Status
from runtime.store import StateStore

D4 = "X1-TEST-D4"


def world(cargo: dict[str, int] | None = None, at: str = "X1-TEST-A1", sell_step: int = 10) -> FakeServer:
    """A1 (start) -- D4 (60, 0) takes IRON_ORE at 100, 15 a sale, 10 less after each. SHIP-1 holds `cargo`."""
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint(D4, 60, 0)
    server.add_good(D4, "IRON_ORE", "IMPORT", price=110, volume=15, sell=100, sell_step=sell_step)
    server.add_ship("SHIP-1", at)
    server.ships["SHIP-1"].cargo = dict(cargo or {})
    return server


def drop(**kwargs) -> SellAtMarketState:
    return SellAtMarketState(ship="SHIP-1", good="IRON_ORE", market=D4, **kwargs)


async def run(server: FakeServer, state: SellAtMarketState) -> SellAtMarketState:
    final, _ = await run_actor(server, StateStore.in_memory(), state)
    return final


async def test_flies_to_the_market_and_sells_every_lot_recording_the_falling_price():
    server = world(cargo={"IRON_ORE": 32, "FOOD": 5})
    final = await run(server, drop())
    assert final.status is Status.DONE, final.last_error
    assert [(lot.units, lot.unit_price) for lot in final.lots] == [(15, 100), (15, 90), (2, 80)]
    assert final.dropped == 32 and final.earned == 15 * 100 + 15 * 90 + 2 * 80 and final.cargo == {"FOOD": 5}
    assert server.snapshot()["ships"]["SHIP-1"][:2] == ("DOCKED", D4)


async def test_max_units_leaves_the_rest_aboard():
    server = world(cargo={"IRON_ORE": 32})
    final = await run(server, drop(max_units=20))
    assert final.status is Status.DONE and final.dropped == 20 and final.cargo == {"IRON_ORE": 12}


async def test_nothing_aboard_ends_at_once_and_a_market_that_does_not_trade_the_good_fails():
    final = await run(world(), drop())
    assert final.status is Status.DONE and final.dropped == 0
    server = world(cargo={"COPPER_ORE": 5})
    final = await run(server, SellAtMarketState(ship="SHIP-1", good="COPPER_ORE", market=D4))
    assert final.status is Status.FAILED and "does not trade COPPER_ORE" in final.last_error


@pytest.mark.slow
async def test_selling_is_crash_safe():
    report = await assert_crash_safe(lambda: world(cargo={"IRON_ORE": 32}), lambda: drop(max_units=28))
    assert report.scenarios == report.expected_scenarios and report.reference_calls > 5
