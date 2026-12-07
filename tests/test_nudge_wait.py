"""A wait for a nudge with a fallback timer (`awaiting_nudge` + `busy_until`): what ends it early, and what does not."""
import asyncio
from datetime import timedelta
from enum import StrEnum
from typing import Literal

from runtime.actor import Actor, ActorRunner, Outcome, StepContext
from runtime.clock import FakeClock
from runtime.db import memory_engine
from runtime.state import BaseState, Status
from runtime.store import StateStore

POLL = timedelta(minutes=2)
START = FakeClock().now()
GATE: list[asyncio.Event] = []  # [open the gated step, the gated step is in flight]


class WaitPhase(StrEnum):
    WAIT = "WAIT"  # set the nudge wait (after an optional gate, which keeps the step in flight)
    LOOK = "LOOK"  # what a nudge or the timer leads to
    END = "END"


class WaiterState(BaseState):
    kind: Literal["test_nudge_waiter"] = "test_nudge_waiter"
    phase: WaitPhase = WaitPhase.WAIT
    gated: bool = False
    fail_look: int = 0  # LOOK fails this many times first (counted by `failures`, the failed copy is discarded)
    looked_at: list[float] = []  # clock seconds (since start) at each LOOK attempt that succeeded
    reconciled: int = 0


async def waiter_wait(s: WaiterState, ctx: StepContext) -> Outcome:
    if s.gated:
        GATE[1].set()
        await GATE[0].wait()
    s.busy_until = ctx.clock.now() + POLL
    s.awaiting_nudge = True
    return WaitPhase.LOOK


async def waiter_look(s: WaiterState, ctx: StepContext) -> Outcome:
    if s.failures < s.fail_look:
        raise RuntimeError("transient")
    s.looked_at.append((ctx.clock.now() - START).total_seconds())
    return WaitPhase.END


async def waiter_end(s: WaiterState, ctx: StepContext) -> Outcome:
    return None


class Waiter(Actor[WaiterState]):
    State = WaiterState

    @staticmethod
    async def reconcile(s: WaiterState, ctx: StepContext) -> None:
        s.reconciled += 1

    steps = {WaitPhase.WAIT: waiter_wait, WaitPhase.LOOK: waiter_look, WaitPhase.END: waiter_end}


def setup() -> tuple[FakeClock, StepContext, StateStore]:
    clock = FakeClock(START)
    return clock, StepContext(api=None, clock=clock), StateStore(memory_engine())


async def test_untouched_wait_runs_to_its_timer():
    clock, ctx, store = setup()
    final = await ActorRunner(WaiterState(), ctx, store).run()
    assert final.status is Status.DONE
    assert final.looked_at[0] >= POLL.total_seconds()


async def test_reloaded_wait_looks_at_once():
    """After a restart a nudge sent meanwhile is lost: the reloaded actor reconciles and looks without waiting."""
    clock, ctx, store = setup()
    saved = WaiterState(phase=WaitPhase.LOOK, awaiting_nudge=True, busy_until=clock.now() + POLL)
    final = await ActorRunner(saved, ctx, store, resumed=True).run()
    assert final.status is Status.DONE and final.reconciled == 1
    assert final.looked_at == [0.0]


async def test_nudge_during_the_step_that_starts_the_wait_ends_it():
    clock, ctx, store = setup()
    GATE[:] = [asyncio.Event(), asyncio.Event()]
    runner = ActorRunner(WaiterState(gated=True), ctx, store)
    task = asyncio.create_task(runner.run())
    await GATE[1].wait()
    runner.nudge()  # arrives before the step has committed its wait
    GATE[0].set()
    final = await task
    assert final.status is Status.DONE
    assert final.looked_at == [0.0]


async def test_nudge_does_not_cut_a_failure_backoff_short():
    """A failed step's retry waits out its backoff, even if the actor had been waiting for a nudge."""
    clock, ctx, store = setup()
    saved = WaiterState(phase=WaitPhase.LOOK, fail_look=1, awaiting_nudge=True, busy_until=clock.now())
    runner = ActorRunner(saved, ctx, store)
    task = asyncio.create_task(runner.run())
    for _ in range(20):
        await asyncio.sleep(0)
        if runner.state.failures:
            break
    assert runner.state.failures == 1 and not runner.state.awaiting_nudge
    runner.nudge()
    final = await task
    assert final.status is Status.DONE
    assert final.looked_at[0] >= 2.0  # backoff_seconds(1)
