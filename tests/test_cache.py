import sqlite3
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from support.travel import GATHER, SHIP, WAYPOINTS
from support.travel import world as travel_world

from actors.fetch import FetchAgentState, FetchMarketState, FetchShipsState, FetchShipState, FetchWaypointsState
from actors.travel import TravelState
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from models.systems.market import Market
from models.systems.waypoint import Waypoint
from runtime import db
from runtime.actor import StepContext
from runtime.cache import SHIPS_LIST_KEY, SqlFetchCache, waypoints_list_key
from runtime.cache_tables import MarketGoodRow, ShipRow, WaypointRow, WaypointTraitRow
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

T0 = datetime(2026, 1, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)


def world() -> FakeServer:
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40, fuel_listed_as="exports")
    server.add_waypoint("X1-TEST-C3", 90, 0, sells_fuel=False, marketplace=False)
    server.add_ship("SHIP-1", "X1-TEST-A1", status="IN_ORBIT", fuel=50, fuel_capacity=100)
    return server


async def fetch(server: FakeServer, cache: SqlFetchCache, state):
    """Run one fetch actor with the cache, as an actor would through `Call`."""
    ctx = StepContext(make_api(server.transport()), server.clock, cache=cache)
    async with Supervisor(ctx, StateStore.in_memory()) as supervisor:
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE, final.last_error
    return final


def new_cache() -> SqlFetchCache:
    return SqlFetchCache(StateStore.in_memory().engine)


def market(symbol: str, *, exports=(), imports=(), exchange=(), prices: dict[str, tuple[int, int]] | None = None):
    """A Market as the API returns it; `prices` (good -> (purchase, sell)) only when a ship is there."""
    def items(goods):
        return [{"symbol": g, "name": g, "description": g} for g in goods]
    listing = {**{g: "EXPORT" for g in exports}, **{g: "IMPORT" for g in imports}, **{g: "EXCHANGE" for g in exchange}}
    data = {"symbol": symbol, "exports": items(exports), "imports": items(imports), "exchange": items(exchange)}
    if prices is not None:
        data["tradeGoods"] = [{"symbol": g, "type": listing[g], "tradeVolume": 10, "supply": "HIGH",
                               "purchasePrice": buy, "sellPrice": sell} for g, (buy, sell) in prices.items()]
    return Market.model_validate(data)


def store_market(cache: SqlFetchCache, result: Market, at: datetime, system: str = "X1-TEST"):
    cache.store(FetchMarketState(system=system, waypoint=result.symbol, result=result, fetched_at=at))


# --- ships -------------------------------------------------------------------------------------------------------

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


# --- waypoints ---------------------------------------------------------------------------------------------------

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


# --- markets -----------------------------------------------------------------------------------------------------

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


# --- agent -------------------------------------------------------------------------------------------------------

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


# --- persistence and wiring --------------------------------------------------------------------------------------

async def test_cache_lives_in_the_cache_file_and_survives_a_restart(tmp_path):
    path = tmp_path / "state.db"
    server = world()
    await fetch(server, SqlFetchCache(StateStore.sqlite(path).engine), FetchWaypointsState(system="X1-TEST"))
    tables = {r[0] for r in sqlite3.connect(db.cache_path(path)).execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"ships", "list_snapshots", "waypoints", "waypoint_traits", "markets", "market_goods", "agents"} <= tables

    reopened = SqlFetchCache(StateStore.sqlite(path).engine)
    hit = await fetch(server, reopened, FetchWaypointsState(system="X1-TEST", max_age=HOUR))
    assert hit.from_cache and hit.fetched_at == T0 and server.calls == ["GET " + WAYPOINTS]


async def test_travel_with_the_sql_cache_reads_static_data_once():
    server, store = travel_world(), StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    ctx = StepContext(make_api(server.transport()), server.clock, cache=cache)
    async with Supervisor(ctx, store) as supervisor:
        out = TravelState(ship="SHIP-1", dest="X1-TEST-D4")
        supervisor.add(out)
        assert (await supervisor.wait(out.actor_id)).status is Status.DONE
        assert server.calls[:len(GATHER)] == GATHER
        first_trip = len(server.calls)
        server.calls.clear()
        server.ships["SHIP-1"].fuel = 100  # enough to reach B2, not A1

        back = TravelState(ship="SHIP-1", dest="X1-TEST-A1")  # needs a fuel stop again: markets come from the cache
        supervisor.add(back)
        final = await supervisor.wait(back.actor_id)
    assert final.status is Status.DONE and final.fuel_stations == ["X1-TEST-A1", "X1-TEST-B2", "X1-TEST-G6"]
    assert not any(call.startswith("GET " + WAYPOINTS) for call in server.calls)
    assert server.calls[0] == "GET " + SHIP and len(server.calls) == first_trip - (len(GATHER) - 1)
    # the market at A1 was read with the ship there, so its fuel price is known
    assert [p.market for p in cache.reader.cheapest("FUEL")] == ["X1-TEST-A1"]


async def test_travel_with_the_sql_cache_is_crash_safe():
    report = await assert_crash_safe(lambda: travel_world(fuel=30), lambda: TravelState(ship="SHIP-1",
                                                                                         dest="X1-TEST-D4"),
                                     cache=lambda store: SqlFetchCache(store.engine))
    assert report.scenarios == 2 * report.reference_calls


async def test_run_actor_keeps_the_cache_with_the_store_across_a_restart():
    server, store = travel_world(), StateStore.in_memory()
    sql_cache = lambda s: SqlFetchCache(s.engine)  # noqa: E731
    await run_actor(server, store, FetchWaypointsState(system="X1-TEST"), cache=sql_cache)
    final, calls = await run_actor(server, store, FetchWaypointsState(system="X1-TEST", max_age=HOUR),
                                   cache=sql_cache)
    assert final.from_cache and calls == 0


# --- list fetches: only complete, fresh snapshots answer them ----------------------------------------------------

def fleet_world(ships: int = 3) -> FakeServer:
    server = world()
    for i in range(2, ships + 1):
        server.add_ship(f"SHIP-{i}", "X1-TEST-B2")
    return server


async def test_item_rows_from_single_fetches_never_answer_a_list_fetch():
    server, cache = fleet_world(2), new_cache()
    for symbol in ("SHIP-1", "SHIP-2"):
        await fetch(server, cache, FetchShipState(ship=symbol))
    await fetch(server, cache, FetchMarketState(system="X1-TEST", waypoint="X1-TEST-A1"))
    assert cache.lookup(FetchShipsState()) is None
    assert cache.lookup(FetchWaypointsState(system="X1-TEST")) is None
    listed = await fetch(server, cache, FetchShipsState(max_age=HOUR))
    assert not listed.from_cache and server.calls[-1] == "GET /my/ships"


async def test_a_complete_fresh_snapshot_answers_and_a_stale_one_does_not():
    server, cache = fleet_world(25), new_cache()  # two pages
    first = await fetch(server, cache, FetchShipsState(max_age=HOUR))
    assert first.complete and first.total == 25 and len(first.result) == 25
    assert server.calls == ["GET /my/ships"] * 2
    snapshot = cache.reader.list_snapshot(SHIPS_LIST_KEY)
    assert (snapshot.total, snapshot.members[:2], snapshot.fetched_at) == (25, ["SHIP-1", "SHIP-2"], T0)

    hit = await fetch(server, cache, FetchShipsState(max_age=HOUR))
    assert hit.from_cache and hit.result == first.result and (hit.total, hit.complete) == (25, True)
    assert len(server.calls) == 2
    server.clock.advance(2 * 3600)
    stale = await fetch(server, cache, FetchShipsState(max_age=HOUR))
    assert not stale.from_cache and len(server.calls) == 4


async def test_a_partial_read_records_no_snapshot():
    server, cache = fleet_world(25), new_cache()
    partial = await fetch(server, cache, FetchShipsState(max_count=5))
    assert (len(partial.result), partial.total, partial.complete) == (5, 25, False)
    assert cache.reader.list_snapshot(SHIPS_LIST_KEY) is None and len(cache.reader.ships()) == 5  # items still kept
    again = await fetch(server, cache, FetchShipsState(max_count=5, max_age=HOUR))
    assert not again.from_cache

    waypoints = await fetch(server, cache, FetchWaypointsState(system="X1-TEST", max_count=2))
    assert not waypoints.complete and cache.lookup(FetchWaypointsState(system="X1-TEST")) is None


async def test_a_complete_snapshot_answers_any_max_count():
    server, cache = fleet_world(3), new_cache()
    await fetch(server, cache, FetchShipsState())
    more = await fetch(server, cache, FetchShipsState(max_age=HOUR, max_count=10))  # more than exist: all of them
    assert more.from_cache and (len(more.result), more.total, more.complete) == (3, 3, True)
    fewer = await fetch(server, cache, FetchShipsState(max_age=HOUR, max_count=2))
    assert fewer.from_cache and [s.symbol for s in fewer.result] == ["SHIP-1", "SHIP-2"]
    assert (fewer.total, fewer.complete) == (3, False)
    assert server.calls == ["GET /my/ships"]
    # a read whose max_count was not reached is complete, so it records a snapshot
    server2, cache2 = fleet_world(3), new_cache()
    read = await fetch(server2, cache2, FetchShipsState(max_count=10))
    assert read.complete and cache2.reader.list_snapshot(SHIPS_LIST_KEY).total == 3


async def test_an_unfiltered_snapshot_answers_a_filtered_query_and_not_the_other_way_round():
    server, cache = world(), new_cache()
    await fetch(server, cache, FetchWaypointsState(system="X1-TEST"))
    markets = await fetch(server, cache, FetchWaypointsState(system="X1-TEST", traits="MARKETPLACE", max_age=HOUR))
    assert markets.from_cache and [w.symbol for w in markets.result] == ["X1-TEST-A1", "X1-TEST-B2"]
    assert server.calls == ["GET " + WAYPOINTS]

    server2, cache2 = world(), new_cache()
    await fetch(server2, cache2, FetchWaypointsState(system="X1-TEST", traits="MARKETPLACE"))
    assert cache2.reader.list_snapshot(waypoints_list_key("X1-TEST", "MARKETPLACE")).members == ["X1-TEST-A1",
                                                                                                "X1-TEST-B2"]
    assert cache2.lookup(FetchWaypointsState(system="X1-TEST")) is None
    assert cache2.lookup(FetchWaypointsState(system="X1-TEST", traits="SHIPYARD")) is None
    assert cache2.lookup(FetchWaypointsState(system="X1-TEST", traits="MARKETPLACE")) is not None


def test_a_filter_that_cached_data_cannot_evaluate_is_a_miss():
    cache = new_cache()
    unknown = Waypoint(symbol="X1-TEST-A1", type="PLANET", x=0, y=0)  # traits not included
    cache.store(FetchWaypointsState(system="X1-TEST", result=[unknown], total=1, complete=True, fetched_at=T0))
    assert cache.lookup(FetchWaypointsState(system="X1-TEST"))[0] == [unknown]
    assert cache.lookup(FetchWaypointsState(system="X1-TEST", traits="MARKETPLACE")) is None


async def test_a_snapshot_whose_items_are_gone_is_a_miss():
    server, cache = world(), new_cache()
    await fetch(server, cache, FetchWaypointsState(system="X1-TEST", traits="MARKETPLACE"))
    with Session(cache.engine) as session, session.begin():
        session.delete(session.get(WaypointRow, "X1-TEST-B2"))
    assert cache.lookup(FetchWaypointsState(system="X1-TEST", traits="MARKETPLACE")) is None

    del server.waypoints["X1-TEST-B2"]
    server.clock.advance(60)
    await fetch(server, cache, FetchWaypointsState(system="X1-TEST"))  # a complete list: the newer answer
    filtered, fetched_at = cache.lookup(FetchWaypointsState(system="X1-TEST", traits="MARKETPLACE"))
    assert [w.symbol for w in filtered] == ["X1-TEST-A1"] and fetched_at > T0 + timedelta(seconds=59)


async def test_invalidate_list_drops_snapshots_so_the_next_list_fetch_asks_the_api():
    server, cache = fleet_world(2), new_cache()
    await fetch(server, cache, FetchShipsState())
    server.add_ship("SHIP-3", "X1-TEST-A1")  # e.g. bought
    cache.invalidate_list(SHIPS_LIST_KEY)
    listed = await fetch(server, cache, FetchShipsState(max_age=HOUR))
    assert not listed.from_cache and listed.total == 3

    await fetch(server, cache, FetchWaypointsState(system="X1-TEST"))
    await fetch(server, cache, FetchWaypointsState(system="X1-TEST", traits="MARKETPLACE"))
    cache.invalidate_list(waypoints_list_key("X1-TEST"))  # the base key drops its filtered snapshots too
    assert cache.lookup(FetchWaypointsState(system="X1-TEST")) is None
    assert cache.lookup(FetchWaypointsState(system="X1-TEST", traits="MARKETPLACE")) is None
    assert len(cache.reader.waypoints_with_trait("X1-TEST", "MARKETPLACE")) == 2  # item rows stay


async def test_list_fetches_with_the_sql_cache_are_crash_safe():
    await assert_crash_safe(lambda: fleet_world(25), lambda: FetchShipsState(max_age=HOUR),
                            cache=lambda store: SqlFetchCache(store.engine))
    await assert_crash_safe(lambda: travel_world(fillers=25), lambda: FetchWaypointsState(system="X1-TEST"),
                            cache=lambda store: SqlFetchCache(store.engine))
