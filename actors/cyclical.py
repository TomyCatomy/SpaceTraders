"""
CyclicalActor: one cycle of a ship's work, from parts that are actors.

`CyclicalState` (kind `cyclical`) runs once and ends; its parent starts a new one for the next cycle, choosing with
the `prepare` flag (`Prepare`, default RESET) what runs first:
1. Prepare: INIT runs the `init` actor (the first cycle: get to where a cycle begins), RESET runs the `reset`
   actor (every later cycle: back to square one, e.g. the trip back to where the task's trip begins); TERMINATE runs
   the `terminate` actor and then ends at once, with no condition and no task. The parent picks TERMINATE when no
   more work will come: the ship need not get back to square one, but winds down (e.g. sells what is left, or waits
   somewhere useful for its next lease).
2. Wait for the start condition: `Call` the `start` actor (a `ConditionState`, DONE once the condition holds, with
   `fulfilled`). None: the condition is true at once (a source step with no prerequisites).
3. Run the `task` actor.
Any part may be None, and is then skipped. A condition that ends unfulfilled (or a stop asked with `request_stop`, a
`Supervisor.update` change, which also ends a waiting condition at once) ends the cycle without its task. Every part
is a template: a copy is `Call`ed with the cyclical actor's `ship` filled in (`with_ship`). To run several actors as
one part, make the part a SequenceActor (actors/sequence.py); this actor does not know what its parts are.

Its parts not run yet are its `pending_parts()` and the finished ones are kept in `results` (`done_parts()`), so the
generic helpers of runtime/parts.py reach them: changes for parts not started yet, and accounting afterwards.

Crash safety: each part keeps its own; this actor only records finished parts, saved with the step that consumes the
part. A part interrupted by a crash resumes inside its own state.
"""
from enum import StrEnum
from typing import Any, Literal

from pydantic import SerializeAsAny, field_validator

from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.parts import for_each_part, load_state, load_states, wake, with_ship
from runtime.state import BaseState, finished_sub


class ConditionState(BaseState):
    """
    Base of start conditions: an actor that finishes DONE once its condition holds (`fulfilled=True`), or early,
    unfulfilled, when asked to stop (`stop_requested`).
    """
    ship: str | None = None
    fulfilled: bool = False
    stop_requested: bool = False


# --- CyclicalActor ----------------------------------------------------------------------------------------------------

class Prepare(StrEnum):
    """What a cyclical actor runs before its condition and task."""
    INIT = "INIT"
    RESET = "RESET"
    TERMINATE = "TERMINATE"  # no more work: run `terminate` instead of the cycle, then end


class CyclePhase(StrEnum):
    PREPARE = "PREPARE"
    PREPARED = "PREPARED"
    STARTED = "STARTED"
    DONE_TASK = "DONE_TASK"
    TERMINATED = "TERMINATED"


class CyclicalState(BaseState):
    kind: Literal["cyclical"] = "cyclical"
    phase: CyclePhase = CyclePhase.PREPARE

    ship: str
    prepare: Prepare = Prepare.RESET
    init: SerializeAsAny[BaseState] | None = None  # get to where a cycle begins
    reset: SerializeAsAny[BaseState] | None = None  # back to square one before a later cycle
    terminate: SerializeAsAny[BaseState] | None = None  # wind down: no more cycles will come
    start: SerializeAsAny[ConditionState] | None = None  # None: the condition is always true
    task: SerializeAsAny[BaseState] | None = None
    stop_requested: bool = False  # skip what is left of the cycle

    results: list[SerializeAsAny[BaseState]] = []  # every finished part, in order
    ran_task: bool = False

    @field_validator("init", "reset", "terminate", "start", "task", mode="before")
    @classmethod
    def _load(cls, value: Any) -> Any:
        return load_state(value)

    @field_validator("results", mode="before")
    @classmethod
    def _load_results(cls, value: Any) -> Any:
        return load_states(value)

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}

    def pending_parts(self) -> list[BaseState]:
        parts = {
            CyclePhase.PREPARE: [self.init, self.reset, self.terminate, self.start, self.task],
            CyclePhase.PREPARED: [self.start, self.task],
            CyclePhase.STARTED: [self.task],
        }.get(self.phase, [])
        return [p for p in parts if p is not None]

    def done_parts(self) -> list[BaseState]:
        return list(self.results)

    def in_task(self) -> bool:
        """Whether its task (the main actor of the cycle) is running now."""
        return self.sub is not None and not self.sub.finished and self.resume == CyclePhase.DONE_TASK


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
