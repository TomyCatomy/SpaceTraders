"""Ships read from the cache are as of now: an ended flight reads IN_ORBIT without a reload of the fleet list."""
from datetime import timedelta

from support.buy_ships import _fetch
from support.dispatcher import STATION_B, B, policy, settle, world

from actors.dispatcher import Dispatcher
from actors.fetch import FetchShipsState, FetchShipState
from harness.crash import make_api
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from runtime.supervisor import Supervisor

FLIGHT, COOLDOWN = timedelta(seconds=100), timedelta(seconds=60)


async def _flying(server, store) -> SqlFetchCache:
    """A cache holding the fleet as read while SHIP-1 flew to B with a cooldown running."""
    ship = server.ships["SHIP-1"]
    now = server.clock.now()
    ship.status, ship.origin, ship.destination = "IN_TRANSIT", ship.location, B
    ship.departure, ship.arrival = now, now + FLIGHT
    ship.cooldown_total, ship.cooldown_until = 60, now + COOLDOWN
    cache = SqlFetchCache(store.engine)
    await _fetch(server, cache, FetchShipsState())
    StepContext(make_api(server.transport()), server.clock, cache=cache)  # binds the clock
    return cache


def _views(cache):
    reader = cache.reader
    return [reader.ship("SHIP-1").value, reader.ship_written_back("SHIP-1").value,
            reader.ships(waypoint=B)[0].value if reader.ships(waypoint=B) else reader.ships()[0].value,
            reader.fleet().value[0]]


async def test_every_ship_read_lands_a_flight_once_its_arrival_and_the_margin_have_passed():
    server, store = world(ships=1), StateStore.in_memory()
    cache = await _flying(server, store)
    server.clock.advance(FLIGHT.total_seconds())  # our clock may be ahead of the server's: not yet
    assert {s.nav.status for s in _views(cache)} == {"IN_TRANSIT"}
    server.clock.advance(1)
    for ship in _views(cache):
        assert (ship.nav.status, ship.nav.waypointSymbol, ship.cooldown.remainingSeconds) == ("IN_ORBIT", B, 0)
    assert cache.lookup(FetchShipState(ship="SHIP-1"))[0].nav.status == "IN_ORBIT"
    fetched_at = cache.reader.fleet().fetched_at
    assert cache.reader.ship("SHIP-1").fetched_at == fetched_at


async def test_the_stored_row_is_what_the_api_said():
    server, store = world(ships=1), StateStore.in_memory()
    await _flying(server, store)
    server.clock.advance(3600)
    offline = SqlFetchCache(store.engine).reader  # no clock bound
    assert offline.ship("SHIP-1").value.nav.status == "IN_TRANSIT"


async def test_the_dispatcher_sees_an_arrival_without_reading_the_fleet_again():
    server, store = world(ships=1), StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    context = StepContext(make_api(server.transport()), server.clock, cache=cache)
    async with Supervisor(context, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy(STATION_B))
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        server.clock.advance(1800)
        dispatcher.rescan(fresh=False)
        await settle(supervisor, dispatcher)
        state = dispatcher.scan_state()
        assert server.calls.count("GET /my/ships") == 1
        assert state.scanned_at == server.clock.now()  # the time of the scan, not of the list's read
        assert state.ships["SHIP-1"].nav_status != "IN_TRANSIT"
