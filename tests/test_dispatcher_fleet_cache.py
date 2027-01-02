"""The dispatcher reuses a recent fleet list; a purchase, a flight during the read and age are still seen."""
import httpx
from support.dispatcher import STATION_B, A, B, policy, settle, world

from actors.dispatcher import Dispatcher, DispatcherPolicy
from actors.jobs import ShipInfo
from harness.crash import make_api
from runtime.actor import StepContext
from runtime.cache import SHIPS_LIST_KEY, SqlFetchCache
from runtime.store import StateStore
from runtime.supervisor import Supervisor


def _cached_supervisor(server, store, cache, transport=None) -> Supervisor:
    return Supervisor(StepContext(make_api(transport or server.transport()), server.clock, cache=cache), store)


async def _rescan(supervisor, dispatcher) -> None:
    dispatcher.rescan(fresh=False)
    await settle(supervisor, dispatcher)


async def test_scans_reuse_the_list_until_it_is_old_or_invalidated():
    server, store = world(ships=1), StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    async with _cached_supervisor(server, store, cache) as supervisor:
        dispatcher = Dispatcher(supervisor, policy(STATION_B))
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        assert server.calls.count("GET /my/ships") == 1  # the scan after the job came from the cache
        assert dispatcher.scan_state().ships["SHIP-1"].waypoint == B  # as the job wrote it back

        server.add_ship("SHIP-2", A)
        await _rescan(supervisor, dispatcher)
        assert set(dispatcher.scan_state().ships) == {"SHIP-1"}
        cache.invalidate_list(SHIPS_LIST_KEY)  # as after a purchase
        await _rescan(supervisor, dispatcher)
        assert set(dispatcher.scan_state().ships) == {"SHIP-1", "SHIP-2"}

        reads = server.calls.count("GET /my/ships")
        server.clock.advance(3601)
        await _rescan(supervisor, dispatcher)
        assert server.calls.count("GET /my/ships") == reads + 1
        dispatcher.rescan()  # asked for by hand: read again, however young the list is
        await settle(supervisor, dispatcher)
        assert server.calls.count("GET /my/ships") == reads + 2


async def test_a_list_read_while_a_ship_was_bought_is_not_reused():
    server, store = world(ships=1), StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    inner = server.transport()

    async def handle(request: httpx.Request) -> httpx.Response:
        response = await inner.handle_async_request(request)
        if request.url.path.endswith("/my/ships") and "SHIP-2" not in server.ships:
            server.add_ship("SHIP-2", A)  # bought after this page was read
            cache.invalidate_list(SHIPS_LIST_KEY)
        return response

    async with _cached_supervisor(server, store, cache, httpx.MockTransport(handle)) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        assert cache.reader.fleet() is None
        await _rescan(supervisor, dispatcher)
        assert set(dispatcher.scan_state().ships) == {"SHIP-1", "SHIP-2"}


async def test_a_write_back_during_the_read_is_kept():
    server, store = world(ships=1), StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    inner = server.transport()

    async def handle(request: httpx.Request) -> httpx.Response:
        response = await inner.handle_async_request(request)
        if request.url.path.endswith("/my/ships") and (known := cache.reader.ship("SHIP-1")) is not None:
            server.clock.advance(1)
            nav = known.value.nav.model_copy(update={"waypointSymbol": B})
            cache.note_ship_parts("SHIP-1", server.clock.now(), nav=nav)
            server.clock.advance(1)
        return response

    async with _cached_supervisor(server, store, cache, httpx.MockTransport(handle)) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        server.clock.advance(3601)
        await _rescan(supervisor, dispatcher)
        assert cache.reader.ship("SHIP-1").value.nav.waypointSymbol == B


def test_a_stored_policy_gets_the_default_age():
    assert DispatcherPolicy.model_validate({"rules": [], "rescan_seconds": 600}).fleet_max_age_seconds == 3600


def test_an_ended_flight_reads_as_in_orbit():
    now = world().clock.now()
    ship = ShipInfo(symbol="S", role="HAULER", frame="F", system="X", waypoint="W", nav_status="IN_TRANSIT",
                    arrival=now)
    assert ship.landed(now).nav_status == "IN_ORBIT"
    assert ship.model_copy(update={"arrival": None}).landed(now).nav_status == "IN_TRANSIT"
