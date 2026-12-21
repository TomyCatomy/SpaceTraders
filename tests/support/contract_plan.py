"""Shared helpers of the contract_plan tests."""
from actors.contract_plan import ContractPlanState
from actors.jobs import ShipInfo
from actors.travel import TravelState
from harness.crash import run_actor
from harness.fake_server import FakeServer
from runtime.cache import SqlFetchCache
from runtime.store import StateStore

ASTEROID = "X1-TEST-B9"


def world(units: int = 30, accepted: bool = False, contract: bool = True, price_step: int = 0, credits: int = 100_000,
          status: str = "DOCKED", good: str = "IRON_ORE") -> FakeServer:
    """
    A1 (start) -- S1 (30, 0) exports IRON_ORE at 40 -- D4 (60, 0) wants it. S2 (0, 50) exchanges IRON_ORE at 30
    (a longer trip; its price is not visible from afar) and imports GOLD_ORE. B9 (40, 30) is an asteroid with common
    metal deposits (IRON_ORE, COPPER_ORE; no market). The hauler SHIP-1 (40-unit hold) is at A1, with BUY-1 and
    MINER-1 (a mining laser) beside it.
    """
    server = FakeServer(credits=credits)
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-S1", 30, 0)
    server.add_waypoint("X1-TEST-S2", 0, 50)
    server.add_waypoint("X1-TEST-D4", 60, 0)
    server.add_asteroid(ASTEROID, 40, 30, deposits=["COPPER_ORE", "COPPER_ORE", "COPPER_ORE", "IRON_ORE"])
    server.add_good("X1-TEST-S1", "IRON_ORE", "EXPORT", price=40, volume=15, price_step=price_step)
    server.add_good("X1-TEST-S2", "IRON_ORE", "EXCHANGE", price=30, volume=15, price_step=price_step)
    server.add_good("X1-TEST-D4", "IRON_ORE", "IMPORT", price=90, volume=15)
    server.add_good("X1-TEST-D4", "COPPER_ORE", "IMPORT", price=90, volume=15)
    server.add_good("X1-TEST-S2", "GOLD_ORE", "IMPORT", price=90, volume=15)
    server.add_ship("SHIP-1", "X1-TEST-A1", status=status)
    server.add_ship("BUY-1", "X1-TEST-A1")
    server.add_ship("MINER-1", "X1-TEST-A1", mounts=["MOUNT_MINING_LASER_I"])
    if contract:
        server.contract("C1", (good, "X1-TEST-D4", units), accepted=accepted)
    return server


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


def plan(**kwargs) -> ContractPlanState:
    return ContractPlanState(ship="SHIP-1", **kwargs)


async def run(server: FakeServer, state: ContractPlanState) -> ContractPlanState:
    final, calls = await run_actor(server, StateStore.in_memory(), state)
    assert calls == len(server.calls)
    return final


def ship_info(symbol: str = "SHIP-1", cargo_capacity: int = 40) -> ShipInfo:
    return ShipInfo(symbol=symbol, role="COMMAND", frame="FRAME_FRIGATE", system="X1-TEST", waypoint="X1-TEST-A1",
                    nav_status="DOCKED", cargo_capacity=cargo_capacity)


def travels(node) -> list[TravelState]:
    """Every TravelState template in a supplier tree (its parts and theirs)."""
    found = [node] if isinstance(node, TravelState) else []
    for value in dict(node).values():
        for item in (value if isinstance(value, list) else [value]):
            if hasattr(item, "kind"):
                found += travels(item)
            elif isinstance(item, list):
                found += [t for sub in item for t in travels(sub)]
    return found
