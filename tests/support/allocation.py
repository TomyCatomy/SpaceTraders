"""Shared helpers of the manual allocation tests: a dispatcher over the FakeServer, with pools of HoldState copies."""
import asyncio
from contextlib import asynccontextmanager
from typing import Any

from actors.dispatcher import Dispatcher, DispatcherPolicy, DispatcherState
from runtime.control import StartPool
from runtime.leases import ship_lease
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from support.dispatcher import policy, supervisor_for, world
from support.multi_ship import HoldState, cycle

HOLD = HoldState().model_dump(mode="json")  # a pool template: holds its ship until nudged
CYCLE = cycle().model_dump(mode="json")  # a cyclical template: init, then task, each holding until nudged


@asynccontextmanager
async def allocation_world(dispatcher_policy: DispatcherPolicy | None = None, ships: int = 4):
    """A started Dispatcher over a FakeServer with SHIP-1..n (COMMAND role) at one waypoint."""
    server = world(ships=ships)
    async with supervisor_for(server, StateStore.in_memory()) as supervisor:
        dispatcher = Dispatcher(supervisor, dispatcher_policy or policy())
        await dispatcher.start()
        await quiet(supervisor, dispatcher)
        yield supervisor, dispatcher


async def quiet(supervisor: Supervisor, dispatcher: Dispatcher, limit: int = 5000, still: int = 30) -> None:
    """Run until the dispatcher has scanned and is parked, and no actor has changed for `still` loop turns."""
    last, unchanged = None, 0
    for _ in range(limit):
        now = supervisor.snapshot()
        unchanged = unchanged + 1 if now == last else 0
        scanned = supervisor.get(dispatcher.actor_id).ships
        if unchanged >= still and scanned and supervisor.is_parked(dispatcher.actor_id):
            return
        last = now
        await asyncio.sleep(0)
    raise AssertionError(f"not quiet: {[(s.kind, str(s.phase)) for s in supervisor.running()]}")


async def start_pool(dispatcher: Dispatcher, ships: list[str], **fields: Any) -> str:
    result = await dispatcher.execute(StartPool(template=fields.pop("template", HOLD), ships=ships, **fields))
    assert result.ok, result.error
    return result.actor_id


def held(dispatcher: Dispatcher) -> list[str]:
    state = dispatcher._dispatcher_state()
    assert isinstance(state, DispatcherState)
    return sorted(state.held)


def holder_kinds(supervisor: Supervisor, ship: str) -> list[str]:
    return sorted(supervisor.get(a).kind for a in supervisor.leases.holders(ship_lease(ship)))
