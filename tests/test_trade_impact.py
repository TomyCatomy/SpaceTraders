"""Our own effect on prices: trades since a quote was read, and other trade actors' pending plans."""
from datetime import timedelta
from types import SimpleNamespace

from support.trade import A1, B1, S1, T0, order, seed, seeded_cache, world

from actors.trade import Quote, TradePlan
from actors.trade.impact import Flow, adjusted, ledger_flows, pending_flows
from actors.trade.reading import _plans
from harness.crash import assert_crash_safe
from runtime.cache import SqlFetchCache
from runtime.clock import FakeClock
from runtime.store import StateStore

QUOTE = Quote(market=B1, good="COPPER", listing="EXPORT", purchase_price=100, sell_price=90, trade_volume=10, at=T0)
LATER, EARLIER = T0 + timedelta(minutes=1), T0 - timedelta(minutes=1)


def test_purchases_after_the_quote_raise_both_prices():
    [q] = adjusted([QUOTE], [Flow(B1, "COPPER", 20, LATER)], 0.05)
    assert (q.purchase_price, q.sell_price) == (110, 99)  # 1.05 ** 2


def test_sales_lower_them_and_fractions_of_a_volume_count():
    [q] = adjusted([QUOTE], [Flow(B1, "COPPER", -5, LATER)], 0.05)
    assert (q.purchase_price, q.sell_price) == (round(100 * 0.95 ** 0.5), round(90 * 0.95 ** 0.5))


def test_trades_the_quote_already_shows_or_elsewhere_do_not_count():
    flows = [Flow(B1, "COPPER", 30, EARLIER), Flow(S1, "COPPER", 30, LATER), Flow(B1, "IRON", 30, LATER)]
    assert adjusted([QUOTE], flows, 0.05) == [QUOTE]


def test_pending_flows_always_count_and_net_out():
    flows = [Flow(B1, "COPPER", 10), Flow(B1, "COPPER", -10, LATER)]
    assert adjusted([QUOTE], flows, 0.05) == [QUOTE]
    [q] = adjusted([QUOTE], [Flow(B1, "COPPER", 10)], 0.05)
    assert q.purchase_price == 105


def _plan(units: int = 30) -> TradePlan:
    return TradePlan(good="COPPER", buy_market=B1, sell_market=S1, units=units, buy_price=50, sell_price=120,
                     buy_volume=10, sell_volume=10, cost=1, revenue=2, fuel=0, fuel_cost=0, seconds=10, profit=1,
                     profit_per_hour=360)


def test_pending_flows_of_other_trade_actors():
    buying = order(plan=_plan(), target_units=30, cargo={"COPPER": 10})
    selling = order(plan=_plan(), target_units=20, cargo={"COPPER": 20}, selling=True)
    own, idle = order(plan=_plan()), order()
    flows = pending_flows([buying, selling, own, idle, SimpleNamespace(kind="scout")], own.actor_id)
    assert flows == [Flow(B1, "COPPER", 20), Flow(S1, "COPPER", -30), Flow(S1, "COPPER", -20)]


def test_ledger_flows_are_our_market_transactions():
    cache = SqlFetchCache(StateStore.in_memory().engine)
    entries = [_entry("PURCHASE", -500, 10, "a"), _entry("SELL", 1_200, 10, "b", S1),
               {**_entry("SHIP_PURCHASE", -9, 1, "c"), "good": "SHIP_PROBE"}]
    cache.note_ledger(entries, LATER)
    flows = ledger_flows(cache.reader, T0)
    assert sorted(flows, key=lambda f: f.units) == [Flow(S1, "COPPER", -10, LATER), Flow(B1, "COPPER", 10, LATER)]
    assert ledger_flows(None, T0) == []


def _entry(kind: str, amount: int, units: int, key: str, waypoint: str = B1) -> dict:
    return {"key": key, "at": LATER, "kind": kind, "amount": amount, "ship": "SHIP-1", "good": "COPPER",
            "units": units, "waypoint": waypoint, "actor_id": None, "actor_kind": None}


def _ctx(cache, running=()) -> SimpleNamespace:
    clock = FakeClock()
    clock.now = lambda: LATER
    return SimpleNamespace(clock=clock, cache=cache, supervisor=SimpleNamespace(running=lambda: list(running)))


def _state(**kwargs):
    return order(system="X1-TEST", location=A1, cargo_capacity=40, speed=30, fuel_capacity=400, credits=100_000,
                 coords={A1: (0, 0), B1: (20, 0), S1: (40, 0)}, **kwargs)


async def test_the_planner_sees_our_trades_since_the_cached_read():
    cache = seed(SqlFetchCache(StateStore.in_memory().engine), world())
    assert (await _plans(_state(), _ctx(cache)))[0].buy_price == 50
    cache.note_ledger([_entry("PURCHASE", -1_500, 30, "a")], LATER)
    best = (await _plans(_state(), _ctx(cache)))[0]
    assert (best.buy_market, best.buy_price) == (B1, 58)  # 50 * 1.05 ** 3


async def test_the_planner_sees_another_ships_plan_on_the_route():
    cache = seed(SqlFetchCache(StateStore.in_memory().engine), world())
    trade = order(plan=_plan(), target_units=30)  # called by a pool copy: found by walking its chain
    other = SimpleNamespace(walk=lambda: [SimpleNamespace(kind="pool", actor_id="p", finished=False), trade])
    best = (await _plans(_state(), _ctx(cache, [other])))[0]
    assert (best.buy_price, best.sell_price) == (58, 103)  # 120 * 0.95 ** 3
    alone = (await _plans(_state(), _ctx(cache)))[0]
    assert (await _plans(_state(), _ctx(cache, [other])))[0].profit < alone.profit


async def test_trade_with_earlier_trades_in_the_ledger_is_crash_safe():
    def cache(store):
        c = seeded_cache(store)
        c.note_ledger([_entry("PURCHASE", -1_000, 20, "earlier")], T0 + timedelta(seconds=1))
        return c

    report = await assert_crash_safe(lambda: world(price_step=1, sell_step=1), lambda: order(rounds=2), cache=cache)
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 10
