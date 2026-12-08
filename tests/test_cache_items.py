"""SqlFetchCache: storing and answering single reads (ships, waypoints, markets, the agent)."""
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from support.cache import HOUR, T0, fetch, market, new_cache, store_market, world
from support.travel import WAYPOINTS

from actors.fetch import FetchAgentState, FetchMarketState, FetchShipState, FetchWaypointsState
from runtime.cache import SqlFetchCache
from runtime.cache_tables import MarketGoodRow, ShipRow, WaypointTraitRow


async def test_ships_are_stored_looked_up_and_upserted():
    server, cache = world(), new_cache()
    first = await fetch(server, cache, FetchShipState(ship="SHIP-1"))
    result, fetched_at = cache.lookup(FetchShipState(ship="SHIP-1"))
    assert result == first.result and fetched_at == T0 and fetched_at.tzinfo is not None

    server.ships["SHIP-1"].location = "X1-TEST-B2"
    server.clock.advance(60)
    await fetch(server, cache, FetchShipState(ship="SHIP-1"))  # max_age None: fetched, and the row replaced
    assert cache.lookup(FetchShipState(ship="SHIP-1"))[1] == T0 + timedelta(seconds=60)
    assert [s.value.symbol for s in cache.reader.ships(waypoint="X1-TEST-B2")] == ["SHIP-1"]
    assert cache.reader.ships(waypoint="X1-TEST-A1") == [] and len(cache.reader.ships(system="X1-TEST")) == 1
    with Session(cache.engine) as session:
        assert session.scalar(select(func.count()).select_from(ShipRow)) == 1
    assert cache.lookup(FetchShipState(ship="SHIP-2")) is None


async def test_max_age_decides_between_cache_and_api():
    server, cache = world(), new_cache()
    await fetch(server, cache, FetchShipState(ship="SHIP-1", max_age=HOUR))
    hit = await fetch(server, cache, FetchShipState(ship="SHIP-1", max_age=HOUR))
    assert hit.from_cache and hit.fetched_at == T0
    server.clock.advance(2 * 3600)
    stale = await fetch(server, cache, FetchShipState(ship="SHIP-1", max_age=HOUR))
    assert not stale.from_cache and cache.reader.ship("SHIP-1").fetched_at == server.clock.now()
    assert server.calls == ["GET /my/ships/SHIP-1"] * 2


async def test_waypoints_keep_api_order_and_traits_and_are_replaced_as_a_whole():
    server, cache = world(), new_cache()
    assert cache.lookup(FetchWaypointsState(system="X1-TEST")) is None  # never listed: no partial answers
    first = await fetch(server, cache, FetchWaypointsState(system="X1-TEST", max_age=HOUR))
    result, fetched_at = cache.lookup(FetchWaypointsState(system="X1-TEST"))
    assert result == first.result and fetched_at == T0
    assert [w.symbol for w in cache.reader.waypoints_with_trait("X1-TEST", "MARKETPLACE")] == ["X1-TEST-A1",
                                                                                                 "X1-TEST-B2"]
    again = await fetch(server, cache, FetchWaypointsState(system="X1-TEST", max_age=HOUR))
    assert again.from_cache and server.calls == ["GET " + WAYPOINTS]

    del server.waypoints["X1-TEST-B2"]
    server.clock.advance(3600 * 2)
    await fetch(server, cache, FetchWaypointsState(system="X1-TEST"))
    assert [w.symbol for w in cache.reader.waypoints("X1-TEST").value] == ["X1-TEST-A1", "X1-TEST-C3"]
    with Session(cache.engine) as session:
        assert list(session.scalars(select(WaypointTraitRow.waypoint))) == ["X1-TEST-A1"]


async def test_storing_the_same_read_twice_is_idempotent():
    server, cache = world(), new_cache()
    state = await fetch(server, cache, FetchWaypointsState(system="X1-TEST"))
    cache.store(state)  # a step retried after a crash stores the same read again
    assert len(cache.reader.waypoints("X1-TEST").value) == 3
    assert len(cache.reader.waypoints_with_trait("X1-TEST", "MARKETPLACE")) == 2


async def test_fetched_markets_have_prices_only_with_a_ship_there():
    server, cache = world(), new_cache()
    await fetch(server, cache, FetchMarketState(system="X1-TEST", waypoint="X1-TEST-A1"))  # SHIP-1 is here
    await fetch(server, cache, FetchMarketState(system="X1-TEST", waypoint="X1-TEST-B2"))
    assert [(p.market, p.purchase_price) for p in cache.reader.cheapest("FUEL")] == [("X1-TEST-A1", 72)]
    assert cache.reader.markets_trading("FUEL") == ["X1-TEST-A1", "X1-TEST-B2"]
    assert cache.reader.markets_trading("FUEL", listing="EXPORT") == ["X1-TEST-B2"]
    assert cache.reader.markets("X1-TEST") == ["X1-TEST-A1", "X1-TEST-B2"]


def test_a_price_less_read_keeps_the_known_prices():
    cache = new_cache()
    priced = market("X1-TEST-A1", exports=["IRON"], imports=["FOOD"], prices={"IRON": (10, 8), "FOOD": (30, 25)})
    store_market(cache, priced, T0)
    later = T0 + HOUR
    store_market(cache, market("X1-TEST-A1", exports=["IRON"], imports=["FOOD"]), later)

    # lookup answers with the latest read as it was: a cached answer never mixes reads of different ages
    result, fetched_at = cache.lookup(FetchMarketState(system="X1-TEST", waypoint="X1-TEST-A1"))
    assert result.tradeGoods is None and fetched_at == later
    # the reader merges in the last known prices, saying when they were seen
    view = cache.reader.market("X1-TEST-A1")
    assert view.market.tradeGoods == priced.tradeGoods and (view.fetched_at, view.prices_at) == (later, T0)
    [iron] = cache.reader.prices("IRON")
    assert (iron.purchase_price, iron.sell_price, iron.listing, iron.prices_at) == (10, 8, "EXPORT", T0)

    # a newer priced read replaces them
    store_market(cache, market("X1-TEST-A1", exports=["IRON"], imports=["FOOD"], prices={"IRON": (12, 9),
                                                                                         "FOOD": (31, 26)}), later)
    assert cache.reader.prices("IRON")[0].purchase_price == 12 and cache.reader.market("X1-TEST-A1").prices_at == later


def test_price_queries_rank_markets_and_filter_by_system_and_age():
    cache = new_cache()
    store_market(cache, market("X1-A-1", exports=["IRON"], prices={"IRON": (10, 8)}), T0, system="X1-A")
    store_market(cache, market("X1-A-2", exchange=["IRON"], prices={"IRON": (14, 13)}), T0 + HOUR, system="X1-A")
    store_market(cache, market("X1-B-1", imports=["IRON"], prices={"IRON": (25, 20)}), T0, system="X1-B")
    store_market(cache, market("X1-B-2", imports=["IRON"]), T0, system="X1-B")  # never priced

    assert [p.market for p in cache.reader.cheapest("IRON")] == ["X1-A-1", "X1-A-2", "X1-B-1"]
    assert [p.market for p in cache.reader.best_sale("IRON")] == ["X1-B-1", "X1-A-2", "X1-A-1"]
    assert [p.market for p in cache.reader.cheapest("IRON", system="X1-A")] == ["X1-A-1", "X1-A-2"]
    assert [p.market for p in cache.reader.cheapest("IRON", since=T0 + HOUR)] == ["X1-A-2"]
    assert cache.reader.markets_trading("IRON", system="X1-B", listing="IMPORT") == ["X1-B-1", "X1-B-2"]
    assert cache.reader.cheapest("GOLD") == []


def test_market_goods_follow_the_listing_and_older_reads_change_nothing():
    cache = new_cache()
    store_market(cache, market("X1-TEST-A1", exports=["IRON", "COPPER"], prices={"IRON": (10, 8),
                                                                                  "COPPER": (5, 4)}), T0)
    store_market(cache, market("X1-TEST-A1", exports=["IRON"]), T0 + HOUR)  # COPPER no longer traded
    assert cache.reader.markets_trading("COPPER") == []
    store_market(cache, market("X1-TEST-A1", exports=["IRON", "GOLD"]), T0)  # an older read: ignored
    assert cache.reader.markets_trading("GOLD") == []
    assert cache.reader.market("X1-TEST-A1").fetched_at == T0 + HOUR
    with Session(cache.engine) as session:
        assert list(session.scalars(select(MarketGoodRow.good))) == ["IRON"]


async def test_agent_is_cached_and_can_be_pinned():
    server, cache = world(), new_cache()
    first = await fetch(server, cache, FetchAgentState())
    assert cache.lookup(FetchAgentState()) == (first.result, T0)
    assert cache.reader.agent("TESTER").value.credits == server.credits
    pinned = SqlFetchCache(cache.engine, agent_symbol="SOMEONE-ELSE")
    assert pinned.lookup(FetchAgentState()) is None


def test_unknown_request_kinds_are_neither_answered_nor_stored():
    cache = new_cache()

    class Other:
        kind, result, fetched_at = "fetch_something_new", object(), T0

    assert cache.lookup(Other()) is None
    cache.store(Other())
