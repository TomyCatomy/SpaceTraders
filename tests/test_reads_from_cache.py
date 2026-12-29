"""Reads an action can do without: the written-back ship, and the market read just before a sale."""
from actors.sell import SellCargoState
from harness.crash import make_api, run_actor
from harness.fake_server import FakeServer
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

A1 = "X1-TEST-A1"
SHIP = "GET /my/ships/SHIP-1"
MARKET = f"GET /systems/X1-TEST/waypoints/{A1}/market"


def world() -> FakeServer:
    server = FakeServer()
    server.add_waypoint(A1, 0, 0)
    server.add_good(A1, "IRON_ORE", "IMPORT", price=90, volume=40)
    server.add_ship("SHIP-1", A1)
    server.ships["SHIP-1"].cargo = {"IRON_ORE": 20}
    return server


async def cached(server: FakeServer) -> tuple[StateStore, SqlFetchCache]:
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    ship = await make_api(server.transport()).fleet.get_ship("SHIP-1")
    cache.note_ship(ship, server.clock.now())
    market = await make_api(server.transport()).systems.get_market("X1-TEST", A1)
    cache.note_market("X1-TEST", market, server.clock.now())
    server.calls.clear()
    return store, cache


def lot() -> SellCargoState:
    return SellCargoState(ship="SHIP-1", planned=True, plan={"IRON_ORE": A1}, min_price={"IRON_ORE": 1})


async def sold(server: FakeServer, store: StateStore, cache: SqlFetchCache):
    final, _ = await run_actor(server, store, lot(), cache=lambda _: cache)
    assert final.status is Status.DONE, final.last_error
    assert final.sold == {"IRON_ORE": 20}
    return final


async def test_a_sale_takes_the_cached_ship_and_the_market_just_read():
    server = world()
    store, cache = await cached(server)
    await sold(server, store, cache)
    assert SHIP not in server.calls and MARKET not in server.calls


async def test_an_older_market_read_is_read_again():
    server = world()
    store, cache = await cached(server)
    await server.clock.sleep(31)
    await sold(server, store, cache)
    assert server.calls.count(MARKET) == 1


async def test_a_cached_hold_without_the_cargo_is_checked_at_the_server():
    server = world()
    server.ships["SHIP-1"].cargo = {}
    store, cache = await cached(server)
    server.ships["SHIP-1"].cargo = {"IRON_ORE": 20}  # the cache missed it
    await sold(server, store, cache)
    assert server.calls.count(SHIP) == 1
