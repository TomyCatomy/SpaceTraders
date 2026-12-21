"""Shared helpers of the extraction tests: a system with an asteroid, a gas giant, two markets and the ships."""
from datetime import timedelta

from actors.extraction import ExtractionState, SiteSpec
from actors.fetch import FetchMarketState, FetchWaypointsState
from harness.fake_server import FakeServer
from models.systems.market import Market
from models.systems.waypoint import Waypoint
from runtime.cache import SqlFetchCache
from runtime.clock import FakeClock
from runtime.store import StateStore

SYSTEM = "X1-TEST"
A1, B1, AST, GAS, FAR = "X1-TEST-A1", "X1-TEST-B1", "X1-TEST-AST", "X1-TEST-GAS", "X1-TEST-FAR"
LASER, SIPHON, SURVEYOR = "MOUNT_MINING_LASER_I", "MOUNT_GAS_SIPHON_I", "MOUNT_SURVEYOR_I"
T0 = FakeClock().now()


def world(transport_hold: int = 16) -> FakeServer:
    """
    A1 (0, 0): market (fuel), buys IRON_ORE at 50 and HYDROCARBON at 40. B1 (60, 0): market (fuel), buys COPPER_ORE at
    120, IRON_ORE at 70 and LIQUID_HYDROGEN at 30. AST (30, 40): asteroid of IRON_ORE, COPPER_ORE and ICE_WATER (no
    market buys ICE_WATER). FAR (400, 400): an asteroid out of range. GAS (0, 60): gas giant of HYDROCARBON and
    LIQUID_HYDROGEN. Miner M1 (laser I: 4 units, 8 hold) at AST, siphon drone D1 (siphon I, 8 hold) at GAS, stores
    ST1 (30 hold) and ST2 (30 hold) at A1, transport T1 (`transport_hold`) at A1, surveyor SV at A1.
    """
    server = FakeServer()
    server.add_waypoint(A1, 0, 0)
    server.add_waypoint(B1, 60, 0)
    server.add_asteroid(AST, 30, 40, ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "ICE_WATER"])
    server.add_asteroid(FAR, 400, 400, ["GOLD_ORE"])
    server.add_gas_giant(GAS, 0, 60, ["HYDROCARBON", "LIQUID_HYDROGEN"])
    for market, good, sell in [(A1, "IRON_ORE", 50), (A1, "HYDROCARBON", 40), (B1, "COPPER_ORE", 120),
                               (B1, "IRON_ORE", 70), (B1, "LIQUID_HYDROGEN", 30)]:
        server.add_good(market, good, "IMPORT", price=sell + 10, volume=10, sell=sell)
    _ships(server, transport_hold)
    return server


def _ships(server: FakeServer, transport_hold: int) -> None:
    drone = dict(cargo_capacity=8, fuel=100, fuel_capacity=100, speed=10, role="EXCAVATOR", frame="FRAME_DRONE")
    server.add_ship("M1", AST, status="IN_ORBIT", mounts=[LASER], **drone)
    server.add_ship("D1", GAS, status="IN_ORBIT", mounts=[SIPHON], **drone)
    for store in ("ST1", "ST2"):
        server.add_ship(store, A1, cargo_capacity=30, speed=10, role="HAULER", frame="FRAME_LIGHT_FREIGHTER")
    server.add_ship("T1", A1, cargo_capacity=transport_hold, speed=10, role="HAULER", frame="FRAME_LIGHT_FREIGHTER")
    server.add_ship("SV", A1, mounts=[SURVEYOR], cargo_capacity=0, speed=10, role="SURVEYOR", frame="FRAME_DRONE")


def seed(cache: SqlFetchCache, server: FakeServer | None = None) -> SqlFetchCache:
    """The waypoint list and every market's prices in the cache, as scouts would leave them (once per database)."""
    if cache.reader.markets(SYSTEM):
        return cache
    server = server or world()
    waypoints = [Waypoint.model_validate(server._waypoint_json(wp)) for wp in server.waypoints.values()]
    cache.store(FetchWaypointsState(system=SYSTEM, result=waypoints, total=len(waypoints), complete=True,
                                    fetched_at=T0))
    for symbol in [s for s, wp in server.waypoints.items() if wp.marketplace]:
        probe = server.add_ship("PROBE-X", symbol, fuel=0, fuel_capacity=0)
        market = Market.model_validate(server._market({}, symbol).json()["data"])
        del server.ships[probe.symbol]
        cache.store(FetchMarketState(system=SYSTEM, waypoint=symbol, result=market, fetched_at=T0))
    return cache


def seeded_cache(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine))


def mine_site(**kwargs) -> SiteSpec:
    return SiteSpec(**{"waypoint": AST, "mode": "MINE", "extractors": ["M1"], "store": "ST1", **kwargs})


def gas_site(**kwargs) -> SiteSpec:
    return SiteSpec(**{"waypoint": GAS, "mode": "SIPHON", "extractors": ["D1"], "store": "ST2", **kwargs})


def extraction(sites: list[SiteSpec] | None = None, transports: tuple[str, ...] = ("T1",), max_trips: int = 1,
               **kwargs) -> ExtractionState:
    return ExtractionState(sites=sites or [mine_site()], transports=list(transports), max_trips=max_trips,
                           time_value=0.1, **kwargs)


LATER = timedelta(hours=1)
