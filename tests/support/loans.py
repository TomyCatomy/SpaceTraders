"""A gate with pool ships lent to it, for the loan release tests."""
from typing import Literal

from actors.dispatcher import Dispatcher
from support.allocation import quiet, start_pool
from support.dispatcher import policy, wait_for
from support.gate import build
from support.multi_ship import Hold, HoldState

LIMITS = {"FAB_MATS": 200, "ADVANCED_CIRCUITRY": 800}  # no cache here: the limits are the budget
POOL_SHIPS = ["SHIP-1", "SHIP-2", "SHIP-3"]


class LendableHoldState(HoldState):
    """A pool copy that may be lent at any time."""
    kind: Literal["test_loans_lendable_hold"] = "test_loans_lendable_hold"

    def lendable(self) -> bool:
        return True


class LendableHold(Hold):
    State = LendableHoldState


async def lent_gate(supervisor, *, batches: bool, borrow: int = 2):
    """A running dispatcher with a pool of three, and a gate with `borrow` ships lent to it, paused: before its first
    batch (`batches` False) or once both ships are in one."""
    dispatcher = Dispatcher(supervisor, policy())
    await dispatcher.start()
    await quiet(supervisor, dispatcher)
    pool_id = await start_pool(dispatcher, POOL_SHIPS, template=LendableHoldState().model_dump(mode="json"))
    await quiet(supervisor, dispatcher)
    gate = build(ship=None, borrow=borrow, max_unit_price=LIMITS)
    supervisor.add(gate)
    await wait_for(lambda: len(supervisor.get(gate.actor_id).borrowed) == borrow and
                   bool(supervisor.get(gate.actor_id).batches) is batches, limit=50_000)
    await supervisor.pause(gate.actor_id)
    return dispatcher, pool_id, gate.actor_id
