"""ScrapShip: sell the hold, fly to a shipyard, scrap; safe to crash anywhere."""
import httpx
from support.hq import running_hq

from actors.fetch import FetchShipsState
from actors.scrap import ScrapShipState
from client.fleet import Fleet
from client.httpx_wrapping.internal_client import InternalClient
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from models.fleet.ship import Ship
from models.systems.market import Market
from runtime.cache import SHIPS_LIST_KEY, SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

A1, Y1, FAR = "X1-TEST-A1", "X1-TEST-Y1", "X1-TEST-F1"
SCRAP = "POST /my/ships/D1/scrap"


def world(cargo: bool = True, yard: bool = True) -> FakeServer:
    """D1 (a mining drone) far out with ore aboard; a market buys it at A1, a shipyard at Y1."""
    server = FakeServer(credits=1_000)
    server.add_waypoint(A1, 0, 0)
    server.add_waypoint(Y1, 10, 0)
    server.add_waypoint(FAR, 30, 0, marketplace=False)
    server.add_good(A1, "IRON_ORE", "IMPORT", price=50, volume=20)
    if yard:
        server.add_shipyard(Y1, "SHIP_MINING_DRONE")
    server.add_ship("D1", FAR, status="IN_ORBIT", fuel=80, fuel_capacity=80, speed=9, cargo_capacity=15,
                    role="EXCAVATOR", frame="FRAME_DRONE", mounts=["MOUNT_MINING_LASER_I"])
    if cargo:
        server.ships["D1"].cargo = {"IRON_ORE": 10}
    return server


def seeded(store: StateStore) -> SqlFetchCache:
    cache = SqlFetchCache(store.engine)
    if not cache.reader.markets("X1-TEST"):
        server = world()
        server.add_ship("P", A1, fuel=0, fuel_capacity=0)
        cache.note_market("X1-TEST", Market.model_validate(server._market({}, A1).json()["data"]), server.clock.now())
    return cache


def scrap() -> ScrapShipState:
    return ScrapShipState(ship="D1")


async def test_client_quotes_and_scraps():
    server = world(cargo=False)
    server.ships["D1"].location, server.ships["D1"].status = Y1, "DOCKED"
    async with httpx.AsyncClient(transport=server.transport(), base_url="https://x/v2") as http:
        fleet = Fleet(InternalClient(http))
        assert (await fleet.get_scrap_ship("D1")).transaction.totalPrice == 10_000
        assert "D1" in server.ships
        assert (await fleet.scrap_ship("D1")).agent.credits == 11_000 and "D1" not in server.ships


async def test_sells_the_hold_then_scraps_at_the_shipyard_and_records_it():
    server, store = world(), StateStore.in_memory()
    final, _ = await run_actor(server, store, scrap(), cache=seeded)
    assert final.status is Status.DONE, final.last_error
    assert server.scrapped == ("D1",) and final.waypoint == Y1
    assert server.credits == 1_000 + 450 + 10_000  # the ore was sold first
    cache = SqlFetchCache(store.engine)
    assert cache.reader.ship("D1") is None and store.leases() == {}
    assert _scrap_entries(cache) == [(10_000, "D1", Y1)]


def listed(store: StateStore) -> SqlFetchCache:
    """`seeded`, with a complete fleet list: D1 and one other ship."""
    cache = seeded(store)
    if cache.reader.list_snapshot(SHIPS_LIST_KEY) is None:
        server = world(cargo=False)
        server.add_ship("D2", A1)
        ships = [Ship.model_validate(server._ship_json(s)) for s in server.ships.values()]
        cache.store(FetchShipsState(result=ships, total=2, complete=True, fetched_at=server.clock.now()))
    return cache


async def test_the_scrapped_ship_leaves_the_fleet_list_which_stays_complete():
    server, store = world(cargo=False), StateStore.in_memory()
    final, _ = await run_actor(server, store, scrap(), cache=listed)
    assert final.status is Status.DONE, final.last_error
    reader = SqlFetchCache(store.engine).reader
    assert [s.symbol for s in reader.fleet().value] == ["D2"] and reader.list_snapshot(SHIPS_LIST_KEY).total == 1


async def test_scrap_with_a_fleet_list_is_crash_safe():
    await assert_crash_safe(world, scrap, cache=listed)


async def test_fails_for_good_without_a_shipyard():
    final, _ = await run_actor(world(cargo=False, yard=False), StateStore.in_memory(), scrap())
    assert final.status is Status.FAILED and "no shipyard" in final.last_error


async def test_scrap_is_crash_safe():
    await assert_crash_safe(world, scrap, cache=seeded)


async def test_a_lost_response_still_records_the_income_once():
    server, store = world(cargo=False), StateStore.in_memory()
    lost = {"done": False}
    handle = server.handle

    def lose(request: httpx.Request) -> httpx.Response:
        response = handle(request)
        if request.url.path.endswith("/scrap") and request.method == "POST" and not lost["done"]:
            lost["done"] = True
            raise httpx.ReadTimeout("lost", request=request)
        return response

    server.handle = lose
    final, _ = await run_actor(server, store, scrap(), cache=seeded)
    assert final.status is Status.DONE, final.last_error
    assert server.calls.count(SCRAP) == 1
    assert _scrap_entries(SqlFetchCache(store.engine)) == [(10_000, "D1", Y1)]


async def test_hq_route_refuses_the_command_ship_and_scraps_a_drone():
    server = world(cargo=False)
    server.headquarters = A1
    server.add_ship("C1", A1, role="COMMAND")
    async with running_hq(server=server) as hq:
        refused = await hq.http.post("/fleet/ships/C1/scrap")
        assert refused.status_code == 422 and refused.json()["code"] == "command_ship"
        assert (await hq.http.post("/fleet/ships/NOPE/scrap")).status_code == 404
        started = await hq.http.post("/fleet/ships/D1/scrap")
        assert started.status_code == 201, started.text
        await hq.supervisor.wait(started.json()["actor_id"])
        assert "D1" not in server.ships and "D1" not in hq.dispatcher.scan_state().ships


def _scrap_entries(cache: SqlFetchCache) -> list[tuple]:
    return [(e.amount, e.ship, e.waypoint) for e in cache.reader.ledger() if e.kind == "SCRAP"]
