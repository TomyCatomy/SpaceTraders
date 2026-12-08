"""List fetches: answered only from complete, fresh list snapshots."""
from datetime import timedelta

from sqlalchemy.orm import Session
from support.cache import HOUR, T0, fetch, new_cache, world
from support.travel import WAYPOINTS
from support.travel import world as travel_world

from actors.fetch import FetchMarketState, FetchShipsState, FetchShipState, FetchWaypointsState
from harness.crash import assert_crash_safe
from harness.fake_server import FakeServer
from models.systems.waypoint import Waypoint
from runtime.cache import SHIPS_LIST_KEY, SqlFetchCache, waypoints_list_key
from runtime.cache_tables import WaypointRow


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
