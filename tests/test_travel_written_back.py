"""TravelTo starting from the cached ship (actors/travel/look.py): when it reads the ship after all, and safety."""
from datetime import timedelta

from support.travel import SHIP, travel, world

from actors.travel.look import SHIP_MAX_AGE
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

READ = "GET " + SHIP


async def cached(server: FakeServer, **moved) -> tuple[StateStore, SqlFetchCache]:
    """A store whose cache holds SHIP-1 as it is now; `moved` then changes the real ship behind the cache's back."""
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    cache.note_ship(await make_api(server.transport()).fleet.get_ship("SHIP-1"), server.clock.now())
    server.calls.clear()
    for name, value in moved.items():
        setattr(server.ships["SHIP-1"], name, value)
    return store, cache


async def trip(server: FakeServer, store: StateStore, cache: SqlFetchCache, dest: str):
    final, _ = await run_actor(server, store, travel(dest=dest), cache=lambda _: cache)
    assert final.status is Status.DONE, final.last_error
    return final


async def test_the_next_trip_starts_from_the_written_back_ship():
    server = world()
    store, cache = await cached(server)
    await trip(server, store, cache, "X1-TEST-B2")
    assert READ not in server.calls
    server.calls.clear()
    await trip(server, store, cache, "X1-TEST-A1")  # from what the first trip's responses wrote back
    assert READ not in server.calls
    assert server.ships["SHIP-1"].location == "X1-TEST-A1"


async def test_a_ship_never_read_in_full_is_read():
    server, store = world(), StateStore.in_memory()
    await trip(server, store, SqlFetchCache(store.engine), "X1-TEST-B2")
    assert server.calls.count(READ) == 1


async def test_an_old_full_read_is_renewed():
    server = world()
    store, cache = await cached(server)
    await server.clock.sleep((SHIP_MAX_AGE + timedelta(seconds=1)).total_seconds())
    final = await trip(server, store, cache, "X1-TEST-B2")
    assert server.calls.count(READ) == 1 and not final.written_back


async def test_a_cache_that_shows_the_ship_at_the_destination_is_checked():
    server = world()
    store, cache = await cached(server, location="X1-TEST-B2")
    await trip(server, store, cache, "X1-TEST-A1")  # the cache still says A1: a trip must not just "arrive"
    assert server.calls[0] == READ and server.ships["SHIP-1"].location == "X1-TEST-A1"


async def test_a_wrong_cached_position_is_replanned_from_a_read():
    server = world()
    store, cache = await cached(server, location="X1-TEST-N3", fuel=10)  # the cache: A1 with a full tank
    final = await trip(server, store, cache, "X1-TEST-B2")
    assert final.hop_failures == 1 and not final.written_back and server.calls.count(READ) >= 1
    assert server.ships["SHIP-1"].location == "X1-TEST-B2"


async def test_crash_safe_from_a_cached_ship():
    def warmed(store: StateStore) -> SqlFetchCache:
        cache = SqlFetchCache(store.engine)
        if cache.reader.ship("SHIP-1") is None:
            cache.note_ship(seen, world().clock.now())
        return cache
    seen = await make_api(world().transport()).fleet.get_ship("SHIP-1")
    report = await assert_crash_safe(world, lambda: travel(dest="X1-TEST-B2"), cache=warmed)
    assert report.scenarios
