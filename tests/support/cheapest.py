"""Shared helpers of the cheapest-source tests: three systems in a row, the dearest yard at home, the cheapest two jumps
away, and the cache a `prospect` run and scouts would leave."""
from contextlib import asynccontextmanager

from actors.dispatcher import Dispatcher
from actors.fetch import FetchJumpGateState, FetchShipyardState, FetchWaypointsState
from harness.crash import make_api
from harness.fake_server import FakeServer
from models.systems.jump_gate import JumpGate
from models.systems.shipyard import Shipyard
from models.systems.waypoint import Waypoint
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.clock import FakeClock
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from support.dispatcher import policy, settle

HOME, NB, FAR = "X1-TEST", "X1-NB", "X1-FAR"
A1, Y1, G1 = "X1-TEST-A1", "X1-TEST-Y1", "X1-TEST-G1"
G2, M2 = "X1-NB-G2", "X1-NB-M2"
G3, Y3 = "X1-FAR-G3", "X1-FAR-Y3"
MINER = "SHIP_MINING_DRONE"
PRICES = {Y1: 60_000, M2: 40_000, Y3: 20_000}
T0 = FakeClock().now()


def three_systems(credits: int = 500_000) -> FakeServer:
    """
    X1-TEST: A1 (0, 0) with SHIP-1 docked, Y1 (30, 40) selling mining drones at 60,000, G1 (100, 0) our gate.
    X1-NB: G2 (0, 0), M2 (60, 0) at 40,000. X1-FAR: G3 (0, 0), Y3 (10, 0) at 20,000. Gates G1 - G2 - G3 (built);
    ANTIMATTER 5,000 at each. Every waypoint sells fuel.
    """
    server = FakeServer(credits=credits)
    for symbol, x in [(A1, 0), (M2, 60), (Y3, 10)]:
        server.add_waypoint(symbol, x, 0)
    server.add_waypoint(Y1, 30, 40)
    server.add_gate(G1, 100, 0, [G2])
    server.add_gate(G2, 0, 0, [G1, G3])
    server.add_gate(G3, 0, 0, [G2])
    for gate in (G1, G2, G3):
        server.add_good(gate, "ANTIMATTER", "EXCHANGE", price=5_000, volume=1)
    for yard, price in PRICES.items():
        server.add_shipyard(yard, MINER, price=price, price_step=1_000)
    server.add_ship("SHIP-1", A1)
    return server


def seed(cache: SqlFetchCache, server: FakeServer, priced: tuple[str, ...] = (Y1, M2, Y3)) -> SqlFetchCache:
    """Every system's waypoints and gate, and every yard (with prices where `priced`, as a probe there would read
    it); `server` is left unchanged. Idempotent (the crash tests seed each run's cache)."""
    if cache.reader.shipyards(HOME):
        return cache
    for system in (HOME, NB, FAR):
        found = [Waypoint.model_validate(server._waypoint_json(w)) for s, w in server.waypoints.items()
                 if s.startswith(system + "-")]
        cache.store(FetchWaypointsState(system=system, result=found, fetched_at=T0, total=len(found), complete=True))
    for gate, links in [(G1, [G2]), (G2, [G1, G3]), (G3, [G2])]:
        cache.store(FetchJumpGateState(system=gate.rsplit("-", 1)[0], waypoint=gate,
                                       result=JumpGate(symbol=gate, connections=links), fetched_at=T0))
    for yard in PRICES:
        cache.store(FetchShipyardState(system=yard.rsplit("-", 1)[0], waypoint=yard,
                                       result=_shipyard(server, yard, yard in priced), fetched_at=T0))
    return cache


def seeded(priced: tuple[str, ...] = (Y1, M2, Y3)):
    """A cache factory for run_actor / assert_crash_safe."""
    return lambda store: seed(SqlFetchCache(store.engine), three_systems(), priced)


def _shipyard(server: FakeServer, yard: str, priced: bool) -> Shipyard:
    probe = server.add_ship("PROBE-X", yard, fuel=0, fuel_capacity=0) if priced else None
    shipyard = Shipyard.model_validate(server._shipyard({}, yard).json()["data"])
    if probe is not None:
        del server.ships[probe.symbol]
    return shipyard


def store_with_cache() -> tuple[StateStore, SqlFetchCache]:
    store = StateStore.in_memory()
    return store, seed(SqlFetchCache(store.engine), three_systems())


def new_ships(server: FakeServer) -> dict[str, str]:
    return {s.symbol: s.location for s in server.ships.values() if s.symbol.startswith("TESTER")}


@asynccontextmanager
async def dispatching(server: FakeServer, store: StateStore):
    """A supervisor over the seeded cache, with a dispatcher that has no rules (it only hands bought ships over)."""
    ctx = StepContext(make_api(server.transport()), server.clock, cache=seed(SqlFetchCache(store.engine), server))
    async with Supervisor(ctx, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        yield supervisor, dispatcher
