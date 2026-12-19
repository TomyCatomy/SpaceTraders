"""Shared helpers of the buy-and-hand tests: a dispatcher whose policy would grab every new drone, and ship orders."""
import asyncio
from contextlib import asynccontextmanager

import httpx

import actors.stay  # noqa: F401 - registers the stay job
from actors.dispatcher import Dispatcher, DispatcherState
from harness.fake_server import FakeServer
from runtime.control import BuyShipsOrder
from runtime.leases import ship_lease
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from support.buy_ships import A1, MINER, Y1, Y2, new_ships
from support.dispatcher import policy, settle, supervisor_for

# What the dispatcher would do with a new mining drone left idle: send it to Y2.
TRAP = {"job": "station", "roles": ["EXCAVATOR"], "params": {"waypoint": Y2}}
STAY_A1 = {"job": "station", "params": {"waypoint": A1, "stay": True}}


def order(**fields) -> BuyShipsOrder:
    """One mining drone at Y1, SHIP-1 standing there."""
    return BuyShipsOrder(**{"ship_type": MINER, "shipyard": Y1, "ship": "SHIP-1", **fields})


@asynccontextmanager
async def running(server: FakeServer, store: StateStore | None = None,
                  transport: httpx.AsyncBaseTransport | None = None, rules: tuple = (TRAP,), settled: bool = True):
    async with supervisor_for(server, store or StateStore.in_memory(), transport) as supervisor:
        dispatcher = Dispatcher(supervisor, policy(*rules))
        await dispatcher.start()
        if settled:
            await settle(supervisor, dispatcher)
        yield supervisor, dispatcher


async def until(condition, limit: int = 20_000) -> None:
    for _ in range(limit):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


def bought(server: FakeServer) -> list[str]:
    return sorted(new_ships(server))


def dispatcher_state(dispatcher: Dispatcher) -> DispatcherState:
    return dispatcher._dispatcher_state()


def holders(supervisor: Supervisor, ship: str) -> list[str]:
    return sorted(supervisor.get(a).kind for a in supervisor.leases.holders(ship_lease(ship)))


def order_done(dispatcher: Dispatcher) -> bool:
    """The order has ended and the dispatcher has dropped every handover record."""
    return ([o["status"] for o in dispatcher.orders(finished=True)] == ["DONE"]
            and not dispatcher_state(dispatcher).handovers)


def to_y2(store: StateStore, ship: str) -> list:
    """Dispatcher station jobs that sent `ship` to Y2 (the trap)."""
    return [s for s in store.load() if s.kind == "travel" and s.ship == ship and s.dest == Y2]
