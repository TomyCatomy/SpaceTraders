"""A contract in one system supplied by an extraction operation in a linked one (two systems, built gates)."""
from actors.contract_plan import ContractPlanState
from actors.extraction import ExtractionState, SiteSpec
from harness.crash import make_api
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from support.jump import A1, M1, NB, T0, seed_gates, two_systems

OP, PLAN = "EX1", "PLAN1"
AST, S1 = "X1-NB-AST", "X1-TEST-S1"


def xsys_world(price: int = 1500, units: int = 12) -> FakeServer:
    """Home X1-TEST (A1 buys, S1 (far) sells IRON_ORE at `price`, gate G1) and X1-NB (gate G2, markets M1 and M2, the
    asteroid AST): miner MINER, store STORE and transport TRANS work at AST, and M1 buys their ores. Contract C1:
    `units` IRON_ORE to A1; the hauler SHIP-1 docks there."""
    server = two_systems()
    server.add_asteroid(AST, 30, 40, ["IRON_ORE", "COPPER_ORE"])
    for good, sell in (("IRON_ORE", 50), ("COPPER_ORE", 60)):
        server.add_good(M1, good, "IMPORT", price=sell + 10, volume=10, sell=sell)
    server.add_waypoint(S1, 800, 0)  # a long trip away: the window for extraction is long enough for a jump
    server.add_good(S1, "IRON_ORE", "EXPORT", price=price, volume=15, sell=1)
    server.add_ship("MINER", AST, status="IN_ORBIT", mounts=["MOUNT_MINING_LASER_I"], cargo_capacity=8, fuel=100,
                    fuel_capacity=100, speed=10, role="EXCAVATOR", frame="FRAME_DRONE")
    for ship in ("STORE", "TRANS"):
        server.add_ship(ship, "X1-NB-M1", cargo_capacity=30, speed=10, role="HAULER", frame="FRAME_LIGHT_FREIGHTER")
    server.ships["SHIP-1"].cargo_capacity, server.ships["SHIP-1"].speed = 40, 10
    server.contract("C1", ("IRON_ORE", A1, units))
    return server


def running_op(**kwargs) -> ExtractionState:
    """The NB extraction, seen to yield IRON_ORE and COPPER_ORE at 4 units per 70 s."""
    site = SiteSpec(waypoint=AST, mode="MINE", extractors=["MINER"], store="STORE")
    return ExtractionState(actor_id=OP, sites=[site], transports=["TRANS"], time_value=0.1, system=NB,
                           site_goods={AST: ["IRON_ORE", "COPPER_ORE"]}, rates={"MINER": [[4.0, 70.0]]}, **kwargs)


def the_plan(**kwargs) -> ContractPlanState:
    return ContractPlanState(actor_id=PLAN, ship="SHIP-1", contract_id="C1", borrow=0, **kwargs)


def supervisor_for(server: FakeServer, store: StateStore) -> Supervisor:
    cache = seed_gates(SqlFetchCache(store.engine), server, T0)
    return Supervisor(StepContext(make_api(server.transport()), server.clock, cache=cache), store)
