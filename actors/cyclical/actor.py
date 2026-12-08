"""The CyclicalActor: run the parts of one cycle in order; and asking a cycle to stop."""
from actors.cyclical.state import ConditionState, CyclePhase, CyclicalState, Prepare
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.parts import for_each_part, wake, with_ship
from runtime.state import BaseState, finished_sub


def _wait_start(s: CyclicalState) -> Outcome:
    if s.stop_requested:
        return None
    if s.start is None:
        return _run_task(s)
    return Call(with_ship(s.start, s.ship), then=CyclePhase.STARTED)


def _run_task(s: CyclicalState) -> Outcome:
    if s.task is None or s.stop_requested:
        return None
    return Call(with_ship(s.task, s.ship), then=CyclePhase.DONE_TASK)


async def cycle_prepare(s: CyclicalState, ctx: StepContext) -> Outcome:
    if s.prepare is Prepare.TERMINATE:
        return None if s.terminate is None else Call(with_ship(s.terminate, s.ship), then=CyclePhase.TERMINATED)
    part = s.init if s.prepare is Prepare.INIT else s.reset
    if part is None:
        return _wait_start(s)
    return Call(with_ship(part, s.ship), then=CyclePhase.PREPARED)


async def cycle_prepared(s: CyclicalState, ctx: StepContext) -> Outcome:
    s.results.append(finished_sub(s, BaseState))
    return _wait_start(s)


async def cycle_started(s: CyclicalState, ctx: StepContext) -> Outcome:
    condition = finished_sub(s, ConditionState)
    s.results.append(condition)
    return _run_task(s) if condition.fulfilled else None


async def cycle_done_task(s: CyclicalState, ctx: StepContext) -> Outcome:
    s.results.append(finished_sub(s, BaseState))
    s.ran_task = True
    return None


async def cycle_terminated(s: CyclicalState, ctx: StepContext) -> Outcome:
    s.results.append(finished_sub(s, BaseState))
    return None


class CyclicalActor(Actor[CyclicalState]):
    State = CyclicalState
    steps = {
        CyclePhase.PREPARE: cycle_prepare,
        CyclePhase.PREPARED: cycle_prepared,
        CyclePhase.STARTED: cycle_started,
        CyclePhase.DONE_TASK: cycle_done_task,
        CyclePhase.TERMINATED: cycle_terminated,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)


def request_stop(state: BaseState) -> None:
    """A `Supervisor.update` change: a cyclical actor ends after its current part, skipping the rest of the cycle (a
    waiting condition ends unfulfilled at once). No-op on other or finished states."""
    if not isinstance(state, CyclicalState) or state.finished:
        return
    state.stop_requested = True
    for node in for_each_part(state):
        if isinstance(node, ConditionState):
            node.stop_requested = True
            wake(node)
