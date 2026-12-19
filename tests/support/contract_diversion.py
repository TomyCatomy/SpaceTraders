"""A contract plan beside a running extraction: the extraction world with a seller of the contract's good."""
import asyncio

from actors.contract_plan import ContractPlanState
from actors.contract_plan.divert_state import DIVERT_WAIT
from actors.dispatcher import Dispatcher
from harness.crash import make_api
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from support.dispatcher import policy
from support.extraction import A1, AST, extraction, seed

OP, PLAN = "EX1", "PLAN1"
S1 = "X1-TEST-S1"


def contract_world(units: int = 20, price: int = 200, seller: tuple[int, int] = (600, 0)) -> FakeServer:
    """The extraction world, S1 (`seller`, by default a long trip away) exporting IRON_ORE at `price`, the hauler
    SHIP-1 (40 hold) at A1, and contract C1 (offered, not accepted): `units` IRON_ORE to A1."""
    from support.extraction import world
    server = world()
    server.add_waypoint(S1, *seller)
    server.add_good(S1, "IRON_ORE", "EXPORT", price=price, volume=15, sell=1)
    server.add_ship("SHIP-1", A1, cargo_capacity=40, speed=10, role="HAULER", frame="FRAME_LIGHT_FREIGHTER")
    server.contract("C1", ("IRON_ORE", A1, units))
    return server


def running_extraction(**kwargs):
    """An extraction at the asteroid, seen to yield IRON_ORE and COPPER_ORE at 4 units per 70 s (what M1 does)."""
    return extraction(actor_id=OP, max_trips=None, site_goods={AST: ["IRON_ORE", "COPPER_ORE"]},
                      rates={"M1": [[4.0, 70.0]]}, **kwargs)


def the_plan(**kwargs) -> ContractPlanState:
    return ContractPlanState(actor_id=PLAN, ship="SHIP-1", contract_id="C1", borrow=0, **kwargs)


def cache_for(server: FakeServer):
    return lambda store: seed(SqlFetchCache(store.engine), server)


def supervisor_with_cache(server: FakeServer, store: StateStore) -> Supervisor:
    ctx = StepContext(make_api(server.transport()), server.clock, cache=cache_for(server)(store))
    return Supervisor(ctx, store)


def patient(clock) -> None:
    """FakeClock passes any wait in one loop turn; give the Dispatcher's answer (a few awaits) time within the
    plan's DIVERT_WAIT, as real time does."""
    jump = clock.sleep

    async def sleep(seconds: float) -> None:
        for _ in range(300 if seconds >= DIVERT_WAIT.total_seconds() / 2 else 0):
            await asyncio.sleep(0)
        await jump(seconds)
    clock.sleep = sleep


async def started(server: FakeServer, store: StateStore, supervisor: Supervisor) -> Dispatcher:
    dispatcher = Dispatcher(supervisor, policy())
    await dispatcher.start()
    return dispatcher
