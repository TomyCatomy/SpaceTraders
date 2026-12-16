"""A contract plan releases the pool ships it borrowed: idle, mid-batch, and paused; the plan's `borrow` falls."""
import asyncio
from typing import Literal

from support.allocation import quiet, start_pool
from support.contract_plan import world
from support.dispatcher import policy, supervisor_for, wait_for
from support.multi_ship import Hold, HoldState

from actors.contract_plan.loans import BORROW_WAIT
from actors.dispatcher import Dispatcher
from runtime.control import RemoveMembers, StartOperation
from runtime.store import StateStore


class PlanLendableState(HoldState):
    kind: Literal["test_plan_lendable"] = "test_plan_lendable"

    def lendable(self) -> bool:
        return True


class PlanLendable(Hold):
    State = PlanLendableState


def patient(clock) -> None:
    """Give the Dispatcher's lending (a few awaits) time within the plan's BORROW_WAIT, as real time does."""
    jump = clock.sleep

    async def sleep(seconds: float) -> None:
        for _ in range(300 if seconds >= BORROW_WAIT.total_seconds() / 2 else 0):
            await asyncio.sleep(0)
        await jump(seconds)
    clock.sleep = sleep


async def lent_plan(supervisor, *, batches: bool):
    """A running dispatcher, a pool of BUY-1, MINER-1 and SHIP-2, and a plan (borrow 2) paused once both are its
    buyers: before its haul has a batch (`batches` False) or while one is running."""
    dispatcher = Dispatcher(supervisor, policy())
    await dispatcher.start()
    await quiet(supervisor, dispatcher)
    template = PlanLendableState().model_dump(mode="json")
    pool = await start_pool(dispatcher, ["BUY-1", "MINER-1", "SHIP-2"], template=template)
    await quiet(supervisor, dispatcher)
    started = await dispatcher.execute(StartOperation(
        kind="contract", ships={"command": ["SHIP-1"]}, params={"contract_id": "C1", "borrow": 2}))
    assert started.ok, started.error
    plan_id = started.actor_id

    def ready() -> bool:
        state = supervisor.get(plan_id)
        haul = state.sub if state.borrowed and state.sub is not None and hasattr(state.sub, "batches") else None
        return len(state.borrowed) == 2 and (haul is not None and bool(haul.batches)) is batches
    await wait_for(ready, limit=100_000)
    await supervisor.pause(plan_id)
    return dispatcher, pool, plan_id


def plan_world():
    server = world(units=100)
    server.add_ship("SHIP-2", "X1-TEST-A1")
    patient(server.clock)
    return server


async def test_an_idle_borrowed_buyer_is_released_from_a_paused_plan_and_borrow_falls():
    async with supervisor_for(plan_world(), StateStore.in_memory()) as supervisor:
        dispatcher, pool, plan_id = await lent_plan(supervisor, batches=False)
        borrowed = list(supervisor.get(plan_id).borrowed)
        result = await dispatcher.execute(RemoveMembers(operation_id=plan_id, ships=[borrowed[0]]))
        assert result.ok, result.error
        await quiet(supervisor, dispatcher)
        state = supervisor.get(plan_id)
        assert state.paused and state.borrowed == borrowed[1:] and borrowed[0] not in state.buyers
        assert state.borrow == 1  # it does not borrow a replacement
        assert list(dispatcher._dispatcher_state().loans) == borrowed
        assert dispatcher._dispatcher_state().loans[borrowed[0]].released  # the paused haul lets go on its next step
        await supervisor.resume(plan_id)
        await wait_for(lambda: borrowed[0] not in dispatcher._dispatcher_state().loans, limit=300_000)
        await quiet(supervisor, dispatcher)
        assert borrowed[0] in supervisor.get(pool).ships
        notes = [h["note"] for h in dispatcher.operation(plan_id)["history"] if h["event"] == "released"]
        assert len(notes) == 1 and "borrow 2 -> 1" in notes[0]


async def test_a_buyer_mid_batch_finishes_it_before_it_goes_back_and_borrow_still_falls():
    async with supervisor_for(plan_world(), StateStore.in_memory()) as supervisor:
        dispatcher, pool, plan_id = await lent_plan(supervisor, batches=True)
        busy = sorted({s for info in supervisor.get(plan_id).sub.batches.values()
                       for s in supervisor.get(plan_id).sub.suppliers[info.supplier].ships()} & set(
                           supervisor.get(plan_id).borrowed))
        assert busy, "a borrowed buyer is in a batch"
        result = await dispatcher.execute(RemoveMembers(operation_id=plan_id, ships=[busy[0]]))
        assert result.ok, result.error
        assert result.finishing == [busy[0]] and dispatcher._dispatcher_state().loans[busy[0]].released
        assert supervisor.get(plan_id).borrow == 1
        await supervisor.resume(plan_id)
        await wait_for(lambda: busy[0] not in dispatcher._dispatcher_state().loans, limit=300_000)
        await quiet(supervisor, dispatcher)
        assert busy[0] in supervisor.get(pool).ships
