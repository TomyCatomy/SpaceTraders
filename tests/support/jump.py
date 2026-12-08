"""Shared helpers of the jump tests: two systems linked by built gates."""
from actors.fetch import FetchJumpGateState, FetchMarketState, FetchWaypointsState
from harness.fake_server import FakeServer
from models.systems.jump_gate import JumpGate
from models.systems.market import Market
from models.systems.waypoint import Waypoint
from runtime.cache import SqlFetchCache
from runtime.clock import FakeClock
from runtime.store import StateStore

HOME, NB = "X1-TEST", "X1-NB"
A1, B1, G1 = "X1-TEST-A1", "X1-TEST-B1", "X1-TEST-G1"  # home: start, a COPPER seller, our gate
G2, M1, M2 = "X1-NB-G2", "X1-NB-M1", "X1-NB-M2"  # the neighbour: its gate, two markets
FAR_GATE = "X1-FAR-G3"  # connected to ours but still being built
T0 = FakeClock().now()


def two_systems(antimatter: int = 5_000, credits: int = 100_000) -> FakeServer:
    """
    Home X1-TEST: A1 (0, 0) and B1 (20, 0) markets, G1 (100, 0) our built gate (its market lists ANTIMATTER at
    `antimatter`), linked to X1-NB-G2 (built) and X1-FAR-G3 (under construction). X1-NB: G2 (0, 0), M1 (30, 0) and
    M2 (60, 0) markets. B1 exports COPPER at 50 and M1 pays 500 for it; M2 exports IRON at 30 and A1 pays 400 for it:
    neither pays within one system, both pay with a jump (5,000). Every market sells fuel; SHIP-1 (tank 400, hold
    40) is docked at A1.
    """
    server = FakeServer(credits=credits)
    for symbol, x in [(A1, 0), (B1, 20), (M1, 30), (M2, 60)]:
        server.add_waypoint(symbol, x, 0)
    server.add_gate(G1, 100, 0, [G2, FAR_GATE])
    server.add_gate(G2, 0, 0, [G1])
    server.add_gate(FAR_GATE, 0, 0, [G1], materials={"FAB_MATS": (10, 0)})
    server.add_good(G1, "ANTIMATTER", "EXCHANGE", price=antimatter, volume=1)
    server.add_good(B1, "COPPER", "EXPORT", price=50, volume=10)
    server.add_good(M1, "COPPER", "IMPORT", price=510, volume=10, sell=500)
    server.add_good(M2, "IRON", "EXPORT", price=30, volume=10)
    server.add_good(A1, "IRON", "IMPORT", price=410, volume=10, sell=400)
    server.add_ship("SHIP-1", A1)
    return server


def markets_as_seen(server: FakeServer) -> list[Market]:
    """Every market read as if a probe were there; `server` is left unchanged."""
    out = []
    for symbol, wp in server.waypoints.items():
        if wp.marketplace:
            probe = server.add_ship("PROBE-X", symbol, fuel=0, fuel_capacity=0)
            out.append(Market.model_validate(server._market({}, symbol).json()["data"]))
            del server.ships[probe.symbol]
    return out


def seed_gates(cache: SqlFetchCache, server: FakeServer, at=T0) -> SqlFetchCache:
    """What `prospect` and scouts leave in the cache: both systems' waypoints, our gate, every market's prices."""
    if cache.reader.markets(HOME):
        return cache
    for system in (HOME, NB, "X1-FAR"):
        found = [Waypoint.model_validate(server._waypoint_json(w)) for s, w in server.waypoints.items()
                 if s.startswith(system + "-")]
        cache.store(FetchWaypointsState(system=system, result=found, fetched_at=at, total=len(found), complete=True))
    cache.store(FetchJumpGateState(system=HOME, waypoint=G1, result=JumpGate(symbol=G1, connections=[G2, FAR_GATE]),
                                   fetched_at=at))
    for market in markets_as_seen(server):
        system = "-".join(market.symbol.split("-")[:2])
        cache.store(FetchMarketState(system=system, waypoint=market.symbol, result=market, fetched_at=at))
    return cache


def gate_cache(store: StateStore) -> SqlFetchCache:
    return seed_gates(SqlFetchCache(store.engine), two_systems())
