"""Shared helpers of the mining tests."""
from actors.mining import MineGoodState
from harness.fake_server import FakeServer
from runtime.cache import SqlFetchCache
from runtime.store import StateStore

A1, AST, AST2 = "X1-TEST-A1", "X1-TEST-AST", "X1-TEST-AST2"


LASER = "MOUNT_MINING_LASER_I"  # FakeServer: 4 units per extraction, 60 s cooldown


def world(need: int = 16, hauler_capacity: int = 16, miners: tuple[str, ...] = ("M1", "M2"),
          miner_mounts: tuple[str, ...] = (LASER,), deposits: tuple[str, ...] = ("IRON_ORE",) * 3 + ("QUARTZ_SAND",),
          accepted: bool = True) -> FakeServer:
    """
    A1 (0, 0): market, fuel, the delivery waypoint. AST (30, 40): a common-metal asteroid, 50 units away. Miners
    (8-unit holds) in orbit at AST; the hauler H1 docked at A1, slow (speed 2: 640 s per leg), so the miners fill their
    holds while it flies. Contract C1: `need` IRON_ORE to A1.
    """
    server = FakeServer()
    server.add_waypoint(A1, 0, 0)
    server.add_asteroid(AST, 30, 40, list(deposits))
    for symbol in miners:
        server.add_ship(symbol, AST, status="IN_ORBIT", mounts=list(miner_mounts), cargo_capacity=8, fuel=100,
                        fuel_capacity=100, speed=10, role="EXCAVATOR", frame="FRAME_DRONE")
    server.add_ship("H1", A1, cargo_capacity=hauler_capacity, speed=2, role="HAULER", frame="FRAME_LIGHT_FREIGHTER")
    server.contract("C1", ("IRON_ORE", A1, need), on_accepted=1_000, on_fulfilled=5_000, accepted=accepted)
    return server


def mine(ship: str = "M1", units: int = 8, **kwargs) -> MineGoodState:
    return MineGoodState(ship=ship, good="IRON_ORE", at=AST, units=units, **kwargs)


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)
