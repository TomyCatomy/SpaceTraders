"""The cached fleet list around purchases: the bought ship joins it, so BuyShips does not reload the fleet."""
import pytest
from support.buy_ships import HAULER, MINER, SURVEYOR, _fetch, new_ships, sql_cache, world

from actors.buy_ships import BuyShipsState
from actors.fetch import FetchShipsState
from harness.crash import Crash, assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.cache import SHIPS_LIST_KEY, SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

LISTING = "GET /my/ships"


def order() -> BuyShipsState:
    return BuyShipsState(order={MINER: 2, HAULER: 1}, ship="SHIP-2")


async def _listed(server: FakeServer, store: StateStore) -> SqlFetchCache:
    """A cache that holds a complete, current fleet list."""
    cache = sql_cache(store)
    await _fetch(server, cache, FetchShipsState())
    return cache


def _members(cache: SqlFetchCache) -> list[str]:
    return sorted(cache.reader.list_snapshot(SHIPS_LIST_KEY).members)


async def test_bought_ships_join_the_cached_list_and_later_orders_reuse_it():
    server, store = world(), StateStore.in_memory()
    cache = await _listed(server, store)
    listed_at = cache.reader.list_snapshot(SHIPS_LIST_KEY).fetched_at
    for ship_type in (SURVEYOR, MINER):
        final, _ = await run_actor(server, store, BuyShipsState(order={ship_type: 1}, ship="SHIP-2"),
                                   cache=lambda _store: cache)
        assert final.status is Status.DONE, final.last_error
    assert server.calls.count(LISTING) == 1  # only the one that filled the cache
    snapshot = cache.reader.list_snapshot(SHIPS_LIST_KEY)
    assert _members(cache) == sorted(server.ships) and snapshot.total == len(server.ships)
    assert snapshot.fetched_at == listed_at  # joining does not make the list any fresher
    assert [s.symbol for s in cache.reader.fleet().value] == list(server.ships)


async def test_an_order_reuses_a_half_hour_old_list():
    server, store = world(), StateStore.in_memory()
    cache = await _listed(server, store)
    await server.clock.sleep(30 * 60)
    final, _ = await run_actor(server, store, BuyShipsState(order={SURVEYOR: 1}, ship="SHIP-2"),
                               cache=lambda _store: cache)
    assert final.status is Status.DONE and server.calls.count(LISTING) == 1


async def test_an_order_lists_the_fleet_again_once_the_cached_list_is_old():
    server, store = world(), StateStore.in_memory()
    cache = await _listed(server, store)
    await server.clock.sleep(61 * 60)
    final, _ = await run_actor(server, store, BuyShipsState(order={SURVEYOR: 1}, ship="SHIP-2"),
                               cache=lambda _store: cache)
    assert final.status is Status.DONE and server.calls.count(LISTING) == 2


async def test_joining_is_idempotent_and_needs_a_list():
    server, store = world(), StateStore.in_memory()
    cache = await _listed(server, store)
    ship = cache.reader.ship("SHIP-1").value.model_copy(update={"symbol": "SHIP-9"})
    for _ in range(2):
        cache.note_bought(ship, server.clock.now())
    assert _members(cache) == ["SHIP-1", "SHIP-2", "SHIP-9"]
    assert cache.reader.list_snapshot(SHIPS_LIST_KEY).total == 3
    cache.invalidate_list(SHIPS_LIST_KEY)
    cache.note_bought(ship, server.clock.now())
    assert cache.reader.list_snapshot(SHIPS_LIST_KEY) is None  # one ship does not make a complete list


async def test_a_list_read_in_flight_during_a_purchase_keeps_the_bought_ship():
    server, store = world(), StateStore.in_memory()
    cache = sql_cache(store)
    read = await _fetch(server, cache, FetchShipsState())
    await server.clock.sleep(1)
    started = server.clock.now()
    await server.clock.sleep(1)
    bought = read.result[0].model_copy(update={"symbol": "SHIP-9"})
    cache.note_bought(bought, server.clock.now())  # bought while the pages were being read
    cache.store(read.model_copy(update={"fetched_at": started}))  # the read, which lacks it, lands afterwards
    assert _members(cache) == ["SHIP-1", "SHIP-2", "SHIP-9"]
    assert cache.reader.list_snapshot(SHIPS_LIST_KEY).total == 3


async def test_a_lost_purchase_response_is_found_by_a_fresh_listing_despite_the_cache():
    reference_server, reference_store = world(), StateStore.in_memory()
    reference_cache = await _listed(reference_server, reference_store)
    await run_actor(reference_server, reference_store, order(), cache=lambda _store: reference_cache)
    first_purchase = reference_server.calls[1:].index("POST /my/ships")
    server, store, state = world(), StateStore.in_memory(), order()
    cache = await _listed(server, store)
    with pytest.raises(Crash):
        await run_actor(server, store, state, crash_at=first_purchase, mode="after", cache=lambda _store: cache)
    assert len(new_ships(server)) == 1 and _members(cache) == ["SHIP-1", "SHIP-2"]
    resumed, _ = await run_actor(server, store, actor_id=state.actor_id, cache=lambda _store: cache)
    assert resumed.status is Status.DONE, resumed.last_error
    assert len(new_ships(server)) == 3 and _members(cache) == sorted(server.ships)
    assert [b.estimated for b in resumed.bought] == [True, False, False]


async def test_crash_safe_with_a_list_already_cached():
    def filled(store: StateStore) -> SqlFetchCache:
        cache = sql_cache(store)
        if cache.reader.list_snapshot(SHIPS_LIST_KEY) is None:
            cache.store(listed)
        return cache

    listed = await _fetch(world(), sql_cache(StateStore.in_memory()), FetchShipsState())
    report = await assert_crash_safe(world, order, cache=filled)
    assert report.scenarios == report.expected_scenarios
