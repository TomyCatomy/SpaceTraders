"""A far asteroid: 200 from the only fuel station, beyond an 80-fuel drone's tank, with waypoints on the way."""
from datetime import timedelta

from actors.extraction import ExtractionState, SiteSpec
from actors.fetch import FetchMarketState, FetchWaypointsState
from harness.fake_server import FakeServer
from models.systems.market import Market
from models.systems.waypoint import Waypoint
from runtime.cache import SqlFetchCache
from runtime.store import StateStore

SYSTEM = "X1-TEST"
A1, W1, W2, FAR, LOST = "X1-TEST-A1", "X1-TEST-W1", "X1-TEST-W2", "X1-TEST-FAR", "X1-TEST-LOST"
LASER, SURVEYOR = "MOUNT_MINING_LASER_I", "MOUNT_SURVEYOR_I"
DRONE = dict(fuel=80, fuel_capacity=80, speed=9, frame="FRAME_DRONE")


def far_world() -> FakeServer:
    """
    A1 (0, 0): the only market and fuel station; buys IRON_ORE at 50. W1 (70, 0), W2 (140, 0): plain waypoints.
    FAR (200, 0): an asteroid of IRON_ORE, 200 fuel from A1. LOST (0, 300): an asteroid with nothing within 80 of it.
    At A1: miner M1 (laser I, 15 hold), surveyor SV (no hold), shuttles ST1 / T1 (tank 300, hold 40, speed 15).
    """
    server = FakeServer()
    server.add_waypoint(A1, 0, 0)
    server.add_waypoint(W1, 70, 0, sells_fuel=False, marketplace=False)
    server.add_waypoint(W2, 140, 0, sells_fuel=False, marketplace=False)
    server.add_asteroid(FAR, 200, 0, ["IRON_ORE"])
    server.add_asteroid(LOST, 0, 300, ["GOLD_ORE"])
    server.add_good(A1, "IRON_ORE", "IMPORT", price=60, volume=20, sell=50)
    server.add_ship("M1", A1, mounts=[LASER], cargo_capacity=15, role="EXCAVATOR", **DRONE)
    server.add_ship("SV", A1, mounts=[SURVEYOR], cargo_capacity=0, role="SURVEYOR", **DRONE)
    for shuttle in ("ST1", "T1"):
        server.add_ship(shuttle, A1, fuel=300, fuel_capacity=300, speed=15, cargo_capacity=40, role="HAULER",
                        frame="FRAME_SHUTTLE")
    return server


def far_seeded(store: StateStore) -> SqlFetchCache:
    """The waypoint list and A1's prices in the cache (once per database)."""
    return seed_far(SqlFetchCache(store.engine))


def seed_far(cache: SqlFetchCache, server: FakeServer | None = None) -> SqlFetchCache:
    if cache.reader.markets(SYSTEM):
        return cache
    server = server or far_world()
    at = server.clock.now()
    waypoints = [Waypoint.model_validate(server._waypoint_json(wp)) for wp in server.waypoints.values()]
    cache.store(FetchWaypointsState(system=SYSTEM, result=waypoints, total=len(waypoints), complete=True,
                                    fetched_at=at))
    server.add_ship("PROBE-X", A1, fuel=0, fuel_capacity=0)  # prices show only with a ship there
    market = Market.model_validate(server._market({}, A1).json()["data"])
    cache.store(FetchMarketState(system=SYSTEM, waypoint=A1, result=market, fetched_at=at))
    return cache


def far_extraction(**site) -> ExtractionState:
    spec = SiteSpec(**{"waypoint": FAR, "extractors": ["M1"], "store": "ST1", **site})
    return ExtractionState(sites=[spec], transports=["T1"], max_trips=1, time_value=0.1, burn=False)


LATER = timedelta(hours=1)
