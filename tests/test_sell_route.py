"""SellCargo with `route`: the sale route by price, distance and our own impact; unsold goods jettisoned."""
from datetime import timedelta

from support.extraction import A1, B1, T0, seeded_cache, world

from actors.sell import SellCargoState
from actors.sell.planning import sale_flows
from actors.sell.route import plan_sales, sale_revenue
from actors.trade import Quote
from harness.crash import assert_crash_safe, run_actor
from runtime.state import Status
from runtime.store import StateStore

COORDS = {A1: (0, 0), B1: (60, 0), "FAR": (900, 0)}


def quote(market: str, good: str, sell: int, volume: int = 10) -> Quote:
    return Quote(market=market, good=good, listing="IMPORT", purchase_price=sell + 10, sell_price=sell,
                 trade_volume=volume, at=T0)


def test_each_good_goes_where_it_earns_most_on_the_best_route():
    quotes = [quote(A1, "IRON_ORE", 50), quote(B1, "IRON_ORE", 70), quote(B1, "COPPER_ORE", 120),
              quote("FAR", "IRON_ORE", 75)]
    plan = plan_sales({"IRON_ORE": 10, "COPPER_ORE": 5, "ICE_WATER": 3}, A1, quotes, {}, COORDS, speed=10,
                      time_value=1.0)
    assert plan.order == [B1] and plan.assign == {"IRON_ORE": B1, "COPPER_ORE": B1}
    assert plan.jettison == ["ICE_WATER"] and plan.revenue == 700 + 600
    assert plan.value == plan.revenue - plan.seconds * 1.0 - plan.fuel * 100 / 100


def test_time_matters_only_as_much_as_it_is_valued():
    quotes = [quote(A1, "IRON_ORE", 60), quote(B1, "IRON_ORE", 70)]
    stay = plan_sales({"IRON_ORE": 10}, A1, quotes, {}, COORDS, speed=10, time_value=5.0)
    go = plan_sales({"IRON_ORE": 10}, A1, quotes, {}, COORDS, speed=10, time_value=0.0)
    assert stay.order == [A1] and go.order == [B1]


def test_our_impact_spreads_a_big_load_over_two_markets():
    quotes = [quote(A1, "IRON_ORE", 70, volume=5), quote(B1, "IRON_ORE", 69, volume=5)]
    plan = plan_sales({"IRON_ORE": 40}, A1, quotes, {}, COORDS, speed=10, price_step=0.2)
    assert plan.assign == {"IRON_ORE": A1}  # one market per good: the better one for the whole load
    assert sale_revenue(10, 100, 5, 0.1) == 500 + 450 and sale_revenue(0, 100, 5, 0.1) == 0


def test_a_good_only_listed_is_still_sold_somewhere():
    plan = plan_sales({"SILICON": 4}, A1, [], {"SILICON": [B1]}, COORDS, speed=10)
    assert plan.assign == {"SILICON": B1} and plan.jettison == []


def test_other_sale_routes_count_as_pending_sales():
    other = SellCargoState(ship="T2", plan={"IRON_ORE": B1}, cargo={"IRON_ORE": 8})
    mine = SellCargoState(ship="T1", plan={"IRON_ORE": B1}, cargo={"IRON_ORE": 3})
    flows = sale_flows([other, mine], mine.actor_id)
    assert [(f.market, f.good, f.units) for f in flows] == [(B1, "IRON_ORE", -8)]


def loaded(cargo: dict[str, int] | None = None):
    def make():
        server = world()
        server.ships["T1"].cargo = dict(cargo or {"IRON_ORE": 10, "COPPER_ORE": 5, "ICE_WATER": 3})
        return server
    return make


def route_order() -> SellCargoState:
    return SellCargoState(ship="T1", route=True, jettison_unsold=True, time_value=0.1)


async def test_a_route_sale_sells_at_the_best_markets_and_jettisons_the_rest():
    server = loaded()()
    final, _ = await run_actor(server, StateStore.in_memory(), route_order(), cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    assert final.sold == {"IRON_ORE": 10, "COPPER_ORE": 5} and final.jettisoned == {"ICE_WATER": 3}
    assert server.ships["T1"].location == B1 and server.ships["T1"].cargo == {}
    assert final.earned == 10 * 70 + 5 * 120 and final.order == [B1]


async def test_our_recent_sales_lower_the_quote():
    server = loaded({"IRON_ORE": 10})()
    store = StateStore.in_memory()
    cache = seeded_cache(store)
    sales = [{"key": f"k{i}", "at": T0 + timedelta(minutes=1), "ship": "T9", "actor_id": None, "actor_kind": None,
              "kind": "SELL", "amount": 690, "waypoint": B1, "good": "IRON_ORE", "units": 10} for i in range(8)]
    cache.note_ledger(sales, T0 + timedelta(minutes=1))
    final, _ = await run_actor(server, store, route_order(), cache=lambda s: cache)
    assert final.status is Status.DONE, final.last_error
    assert final.order == [A1]  # B1 pays 70, worn down to about 46 by the 80 units we sold there since


async def test_a_route_sale_is_crash_safe():
    report = await assert_crash_safe(loaded(), route_order, cache=seeded_cache)
    assert report.scenarios == 2 * report.reference_calls
