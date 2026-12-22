"""BuildGate hands borrowed ships back while it can buy nothing, borrows again, and replans on a new price limit."""
from typing import Literal

from support.allocation import quiet, start_pool
from support.dispatcher import policy, wait_for
from support.gate import D44, F53, GATE, build, gate_world
from support.multi_ship import Hold, HoldState

from actors.build_gate import GatePhase, plan_batches
from actors.dispatcher import Dispatcher
from harness.crash import make_api
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.control import UpdateOperation
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

LIMITS = {"FAB_MATS": 200, "ADVANCED_CIRCUITRY": 800}
PAUSED = {"FAB_MATS": 0, "ADVANCED_CIRCUITRY": 0}


class ReturnLendableState(HoldState):
    """A pool copy that may be lent at any time."""
    kind: Literal["test_gate_return_hold"] = "test_gate_return_hold"

    def lendable(self) -> bool:
        return True


class ReturnLendable(Hold):
    State = ReturnLendableState


async def test_a_paused_gate_gives_its_borrowed_ships_back_and_borrows_again():
    server = gate_world(fab=(600, 0), ships=3)
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)  # a ship's cargo is read from it before it is handed back
    context = StepContext(make_api(server.transport()), server.clock, cache=cache)
    async with Supervisor(context, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await quiet(supervisor, dispatcher)
        template = ReturnLendableState().model_dump(mode="json")
        pool_id = await start_pool(dispatcher, ["SHIP-1", "SHIP-2", "SHIP-3"], template=template)
        await quiet(supervisor, dispatcher)
        state = build(ship=None, borrow=2, max_unit_price=LIMITS)
        gate = state.actor_id
        supervisor.add(state)
        loans = lambda: dispatcher._dispatcher_state().loans  # noqa: E731
        await wait_for(lambda: supervisor.get(gate).spawned_batches >= 2, limit=200_000)
        assert (await dispatcher.execute(UpdateOperation(operation_id=gate, params={"max_unit_price": PAUSED}))).ok
        await wait_for(lambda: not loans() and len(supervisor.get(pool_id).running) == 3, limit=200_000)
        paused = supervisor.get(gate)
        assert paused.borrowed == [] and len(paused.returned) == 2 and not paused.finished
        assert supervisor.get(pool_id).lent == []
        assert (await dispatcher.execute(UpdateOperation(operation_id=gate, params={"max_unit_price": LIMITS}))).ok
        await wait_for(lambda: supervisor.get(gate) is None or supervisor.get(gate).finished, limit=400_000)
        await quiet(supervisor, dispatcher)
        [final] = [s for s in supervisor.store.load() if s.actor_id == gate]
        assert final.status is Status.DONE, final.last_error
        assert server.snapshot()["construction"][GATE]["FAB_MATS"] == (600, 600)
        assert loans() == {}


def test_a_limit_of_zero_without_a_known_price_buys_nothing():
    server = gate_world()
    ctx = StepContext(None, server.clock, cache=SqlFetchCache(StateStore.in_memory().engine))
    state = build(max_unit_price=PAUSED)
    state.gate, state.marketplaces, state.coords = GATE, sorted([F53, D44]), {GATE: (20, 20)}
    state.sells = {F53: {"FAB_MATS": "EXPORT"}, D44: {"ADVANCED_CIRCUITRY": "EXPORT"}}
    state.holds, state.remaining, state.credits = {"SHIP-1": 40}, {"FAB_MATS": 40}, 100_000
    assert plan_batches(state, ctx) == [] and "paused" in state.waiting["FAB_MATS"]


def test_a_live_param_change_ends_the_wait_but_not_a_failures_backoff():
    state = build()
    state.phase = GatePhase.PLAN
    state.params_changed()
    assert state.busy_until is not None and state.busy_until < gate_world().clock.now()
    state.busy_until, state.failures = None, 1
    state.params_changed()
    assert state.busy_until is None
