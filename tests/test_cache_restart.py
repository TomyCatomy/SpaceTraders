"""The cache file across restarts, and actors running with the SQL cache."""
import sqlite3

from support.cache import HOUR, T0, fetch, world
from support.travel import GATHER, SHIP, WAYPOINTS
from support.travel import world as travel_world

from actors.fetch import FetchWaypointsState
from actors.travel import TravelState
from harness.crash import assert_crash_safe, make_api, run_actor
from runtime import db
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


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
        seen = await make_api(server.transport()).fleet.get_ship("SHIP-1")
        cache.note_ship(seen, server.clock.now())  # an action would have written the new fuel back
        server.calls.clear()

        back = TravelState(ship="SHIP-1", dest="X1-TEST-A1")  # needs a fuel stop again: markets come from the cache
        supervisor.add(back)
        final = await supervisor.wait(back.actor_id)
    assert final.status is Status.DONE and final.fuel_stations == ["X1-TEST-A1", "X1-TEST-B2", "X1-TEST-G6"]
    assert not any(call.startswith("GET " + WAYPOINTS) for call in server.calls)
    assert "GET " + SHIP not in server.calls  # the cached ship: what the first trip's actions wrote back
    assert len(server.calls) == first_trip - len(GATHER)
    # the market at A1 was read with the ship there, so its fuel price is known
    assert [p.market for p in cache.reader.cheapest("FUEL")] == ["X1-TEST-A1"]


async def test_travel_with_the_sql_cache_is_crash_safe():
    report = await assert_crash_safe(lambda: travel_world(fuel=30), lambda: TravelState(ship="SHIP-1",
                                                                                         dest="X1-TEST-D4"),
                                     cache=lambda store: SqlFetchCache(store.engine))
    assert report.scenarios == report.expected_scenarios


async def test_run_actor_keeps_the_cache_with_the_store_across_a_restart():
    server, store = travel_world(), StateStore.in_memory()
    sql_cache = lambda s: SqlFetchCache(s.engine)  # noqa: E731
    await run_actor(server, store, FetchWaypointsState(system="X1-TEST"), cache=sql_cache)
    final, calls = await run_actor(server, store, FetchWaypointsState(system="X1-TEST", max_age=HOUR),
                                   cache=sql_cache)
    assert final.from_cache and calls == 0
