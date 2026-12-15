"""BuildGate with no ship of its own: the Dispatcher lends it pool ships and takes them back when the gate is done."""
from typing import Literal

from support.allocation import quiet, start_pool
from support.dispatcher import policy, supervisor_for, wait_for
from support.gate import GATE, build, gate_world
from support.multi_ship import Hold, HoldState

from actors.dispatcher import Dispatcher
from runtime.state import Status
from runtime.store import StateStore

LIMITS = {"FAB_MATS": 200, "ADVANCED_CIRCUITRY": 800}  # no cache here: the limits are the budget


class GateLendableHoldState(HoldState):
    """A pool copy that may be lent at any time (like a trade round with an empty hold)."""
    kind: Literal["test_gate_lendable_hold"] = "test_gate_lendable_hold"

    def lendable(self) -> bool:
        return True


class GateLendableHold(Hold):
    State = GateLendableHoldState


async def test_borrowed_pool_ships_supply_the_gate_and_go_back_to_their_pool():
    server = gate_world(ships=3)
    async with supervisor_for(server, StateStore.in_memory()) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await quiet(supervisor, dispatcher)
        template = GateLendableHoldState().model_dump(mode="json")
        pool_id = await start_pool(dispatcher, ["SHIP-1", "SHIP-2", "SHIP-3"], template=template)
        await quiet(supervisor, dispatcher)
        state = build(ship=None, borrow=2, max_unit_price=LIMITS)
        supervisor.add(state)
        await wait_for(lambda: supervisor.get(state.actor_id) is None or supervisor.get(state.actor_id).finished,
                       limit=200_000)
        await quiet(supervisor, dispatcher)
        [final] = [s for s in supervisor.store.load() if s.actor_id == state.actor_id]
        assert final.status is Status.DONE, final.last_error
        assert server.snapshot()["construction"][GATE] == {"FAB_MATS": (60, 60), "ADVANCED_CIRCUITRY": (10, 10)}
        assert len(final.borrowed) == 2  # a pool keeps its last running copy
        loans = dispatcher._dispatcher_state()
        assert loans.loans == {} and loans.held == []
        assert sorted(supervisor.get(pool_id).ships) == ["SHIP-1", "SHIP-2", "SHIP-3"]
