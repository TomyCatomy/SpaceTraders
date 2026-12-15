"""TradeRoute: trading rounds, rechecks, reserves, crash safety."""
from datetime import timedelta

import pytest
from support.trade import B1, S1, S2, SHIP, T0, markets_as_seen, order, seed, seeded_cache, world

from actors.trade import (
    Quote,
    market_quotes,
    recently_idle,
)
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

WAYPOINTS = "/systems/X1-TEST/waypoints"


def seeded_quotes(server: FakeServer, at=T0) -> dict[str, dict[str, Quote]]:
    return {m.symbol: {q.good: q for q in market_quotes(m, at)} for m in markets_as_seen(server)}


def travel_calls(read_waypoints: bool = False) -> list[str]:
    return ["GET " + SHIP, *(["GET " + WAYPOINTS] if read_waypoints else []), "POST " + SHIP + "/orbit",
            "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock"]


async def test_trades_one_round_from_cached_prices():
    server, store = world(), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server)
    final, calls = await run_actor(server, store, order(burn=False), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE, final.last_error
    assert server.calls == [
        "GET " + SHIP, "GET " + WAYPOINTS, "GET /my/agent", *travel_calls(), f"GET {WAYPOINTS}/{B1}/market",
        "GET /my/agent", *["POST " + SHIP + "/purchase"] * 3, *travel_calls(), f"GET {WAYPOINTS}/{S1}/market",
        *["POST " + SHIP + "/sell"] * 3]
    assert (final.plan, final.rounds_done, final.reason) == (None, 1, None) and not final.out_of_work()
    assert (final.bought, final.spent, final.sold, final.earned) == (30, 1_500, 30, 3_600)
    assert final.profit == 2_100
    [record] = final.history  # the round's plan next to its outcome
    assert (record.good, record.buy_market, record.sell_market, record.units, record.gross) == ("COPPER", B1, S1, 30,
                                                                                             2_100)
    assert record.planned_gross > 0 and record.planned_seconds > 0 and record.seconds > 0
    assert final.round_start is None
    snap = server.snapshot()
    assert snap["credits"] == 100_000 + 2_100  # no refuel needed
    assert snap["cargo"] == {"SHIP-1": []}
    assert snap["ships"]["SHIP-1"][:2] == ("DOCKED", S1)


async def test_trades_without_a_cache_from_given_prices():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), order(quotes=seeded_quotes(server)))
    assert final.status is Status.DONE, final.last_error
    assert final.profit == 2_100 and server.snapshot()["cargo"] == {"SHIP-1": []}


async def test_no_known_prices_means_no_trade():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), order())
    assert final.status is Status.DONE and final.rounds_done == 0
    assert "no trade route" in final.reason and final.out_of_work()  # a pool runs it again later
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, "GET /my/agent"]
    assert recently_idle("SHIP-1") == final.reason


async def test_stale_cached_prices_are_ignored():
    server, store = world(), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server, at=T0 - timedelta(hours=2))
    final, _ = await run_actor(server, store, order(), cache=lambda st: SqlFetchCache(st.engine))
    assert final.rounds_done == 0 and "no trade route" in final.reason
    final, _ = await run_actor(server, store, order(price_max_age=timedelta(hours=3)),
                               cache=lambda st: SqlFetchCache(st.engine))
    assert final.rounds_done == 1


async def test_vanished_margin_is_rechecked_before_buying():
    server, store = world(), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server)
    server.waypoints[B1].goods["COPPER"].price = 115  # since the scout was there
    final, _ = await run_actor(server, store, order(), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE and final.rounds_done == 0
    assert not any(c.endswith("/purchase") for c in server.calls)
    assert "no trade route" in final.reason  # replanned with the fresh price: nothing left
    assert final.replans == 1 and final.location == B1
    assert server.snapshot()["credits"] == 100_000


async def test_vanished_margin_switches_to_another_route():
    server, store = world(), StateStore.in_memory()
    server.add_good(S2, "IRON", "EXPORT", price=10, volume=20)
    server.add_good(B1, "IRON", "IMPORT", price=60, volume=20, sell=50)
    seed(SqlFetchCache(store.engine), server)
    server.waypoints[B1].goods["COPPER"].price = 115
    final, _ = await run_actor(server, store, order(), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE and final.rounds_done == 1, final.reason
    assert (final.bought, final.sold) == (40, 40) and final.profit == 40 * (50 - 10)
    assert server.snapshot()["ships"]["SHIP-1"][1] == B1  # IRON bought at S2 and sold at B1


async def test_keeps_the_credit_reserve():
    server, store = world(credits=10_000), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server)
    final, _ = await run_actor(server, store, order(credit_reserve=9_400, min_profit=100, lean_margin=None),
                               cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE and final.rounds_done == 1, final.reason
    assert final.spent <= 600 and server.snapshot()["credits"] >= 9_400


async def test_rounds_until_no_route_pays():
    server, store = world(price_step=3, sell_step=3), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server)
    final, _ = await run_actor(server, store, order(rounds=None, min_profit=1_000),
                               cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE, final.last_error
    assert final.rounds_done >= 2 and "no trade route" in final.reason
    assert final.bought == final.sold and server.snapshot()["cargo"] == {"SHIP-1": []}
    assert recently_idle("SHIP-1") is None  # it did trade


async def test_uses_the_cargo_already_on_board():
    server, store = world(cargo={"COPPER": 12, "FOOD": 8}), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server)
    final, _ = await run_actor(server, store, order(), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE, final.last_error
    assert (final.bought, final.sold) == (20, 32)  # 20 free; 12 were aboard
    assert server.snapshot()["cargo"] == {"SHIP-1": [("FOOD", 8)]}


@pytest.mark.slow
@pytest.mark.parametrize("rounds", [1, 2])
async def test_trade_is_crash_safe_with_the_cache(rounds):
    report = await assert_crash_safe(lambda: world(price_step=1, sell_step=1), lambda: order(rounds=rounds),
                                     cache=seeded_cache)
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 10


async def test_trade_is_crash_safe_without_a_cache():
    report = await assert_crash_safe(lambda: world(price_step=1, sell_step=1),
                                     lambda: order(quotes=seeded_quotes(world())))
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 10
