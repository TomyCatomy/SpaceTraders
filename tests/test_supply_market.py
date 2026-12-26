"""supply_market: buy at one market, sell at another, within the loss cap."""
from types import SimpleNamespace

import pytest
from support.supply_market import D4, plan, run, sql_cache, world

from harness.crash import assert_crash_safe
from runtime.actor import StepContext
from runtime.clock import FakeClock
from runtime.state import Status


def sales(server) -> list[str]:
    return [call for call in server.calls if call.endswith("/sell")]


async def test_buys_at_one_market_and_sells_at_the_other_until_the_units_are_sold():
    server = world()
    start = server.credits
    final, store = await run(server, plan(units=70))
    assert final.status is Status.DONE, final.last_error
    assert final.sold == 70 and final.reason is None and final.fulfilled
    assert server.snapshot()["cargo"]["SHIP-1"] == []
    assert sum(lot.units for lot in final.lots) == 70 and {lot.unit_price for lot in final.lots} == {81}
    assert final.earned == 70 * 81 and server.credits > start  # 70 x 81 for 70 x 40 and some fuel
    selling = [e.waypoint for e in sql_cache(store).reader.ledger(limit=None) if e.kind == "SELL"]
    assert selling == [D4] * len(final.lots)
    assert final.accepted and "POST /my/contracts" not in " ".join(server.calls)


async def test_two_ships_share_the_units():
    final, _ = await run(world(ships=2), plan(units=100, buyers=["SHIP-2"]))
    assert final.status is Status.DONE, final.last_error
    assert final.sold == 100 and final.acquired >= 100


async def test_a_market_in_another_system_or_not_a_marketplace_fails():
    final, _ = await run(world(), plan(units=10, market="X1-OTHER-A1"))
    assert final.status is Status.FAILED and "one system" in final.last_error
    server = world()
    server.add_waypoint("X1-TEST-Z9", 5, 5, marketplace=False)
    final, _ = await run(server, plan(units=10, market="X1-TEST-Z9"))
    assert final.status is Status.FAILED and "not a marketplace" in final.last_error


async def test_a_falling_sell_price_stops_the_buyers_at_the_loss_cap():
    server = world(sell=60, sell_step=10)  # 60, 50, 40 for the first lots, then 30: below the 40 paid
    final, _ = await run(server, plan(units=200))
    assert final.status is Status.DONE, final.last_error
    assert 0 < final.sold < 200 and final.reason.startswith("loss cap")
    assert "buy limit" in final.reason and final.lots[-1].unit_price < final.lots[0].unit_price
    assert server.snapshot()["cargo"]["SHIP-1"] == []  # what was bought is sold


async def test_a_loss_per_unit_allowance_keeps_buying_through_the_dip():
    server = world(sell=60, sell_step=10)
    final, _ = await run(server, plan(units=60, max_loss_per_unit=40))
    assert final.status is Status.DONE and final.sold == 60 and final.reason is None


async def test_the_total_loss_cap_stops_the_operation():
    server = world(sell=20)  # every unit loses 20 and fuel
    final, _ = await run(server, plan(units=400, max_loss_per_unit=100, max_total_loss=500))
    assert final.status is Status.DONE, final.last_error
    assert 0 < final.sold < 400 and "max_total_loss 500" in final.reason


def test_the_haul_reads_the_live_params_from_its_plan_every_round():
    state = plan(units=70)
    haul = state.haul_state([])
    supervisor = SimpleNamespace(leases=SimpleNamespace(holders=lambda _: [state.actor_id, haul.actor_id]),
                                 get=lambda actor_id: {state.actor_id: state, haul.actor_id: haul}[actor_id])
    state.max_unit_price, state.max_loss_per_unit, state.max_total_loss = 50, 7, 900  # PATCH /operations/{id}
    haul.see_target(StepContext(None, FakeClock(), supervisor=supervisor))
    assert (haul.max_unit_price, haul.max_loss_per_unit, haul.max_total_loss) == (50, 7, 900)
    assert haul.remaining == {"IRON_ORE": 70} and not haul.fulfilled


def test_source_sets_the_extraction_mode_and_units_must_be_positive():
    assert [plan(units=1, source=s).extraction for s in ("auto", "buy", "extract")] == ["auto", "never", "only"]
    with pytest.raises(ValueError, match="positive"):
        plan(units=0)
    assert plan(units=5).deliveries[0].destinationSymbol == D4 and plan(units=5).claims()


@pytest.mark.slow
@pytest.mark.parametrize("units,price_step", [(40, 0), (90, 1)])
async def test_supply_is_crash_safe(units, price_step):
    report = await assert_crash_safe(lambda: world(price_step=price_step), lambda: plan(units=units), cache=sql_cache)
    assert report.scenarios == report.expected_scenarios and report.reference_calls > 10


@pytest.mark.slow
async def test_a_stopped_supply_is_crash_safe():
    report = await assert_crash_safe(lambda: world(sell=60, sell_step=10), lambda: plan(units=200), cache=sql_cache)
    assert report.scenarios == report.expected_scenarios


async def test_a_wound_down_supply_buys_nothing_more_and_ends():
    final, _ = await run(world(), plan(units=400, wind_down=True))
    assert final.status is Status.DONE, final.last_error
    assert final.sold == 0 and "wound down" in final.reason
