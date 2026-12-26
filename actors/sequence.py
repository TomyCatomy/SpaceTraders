"""
SequenceActor: run actors one after the other.

`SequenceBase` is the generic machinery, for any actor whose work is a list of steps each run as a sub-actor: a
`cursor` over `step_count()` steps; each step is built (`build_step(index)`) and `Call`ed, and when it returns the
sequence learns from it (`step_done`) and moves on. Hooks, all overridable on the state class:
- `build_step(index)`: the sub-actor state for step `index`, given what earlier steps taught (e.g. where the ship is).
- `step_done(done)`: learn from a finished step, to pass it on to the next one.
- `step_failed(failed)`: a step ended FAILED or CANCELLED: return a phase to go on elsewhere (e.g. replan), or raise
  (the default: ChildFailed, which fails the sequence).
- `before_step(ctx)`: an outcome to return instead of starting the next step (e.g. wait for a landing), or None.
Every step is a sub-actor of the sequence's own tree, so the lease of a ship passes from one step to the next with
no gap: no other actor can take the ship between two steps.

Subclasses name the two phases the machinery uses (`NEXT_PHASE`, `DONE_PHASE`) in their own phase enum and map them
to `sequence_next` / `sequence_done_step` in their actor's `steps`. TravelTo (actors/travel.py) is one: its steps are
its route's hops.

**SequenceActor** (`SequenceState`, kind `sequence`): the plain one. `steps` is a list of actor templates; each is
`Call`ed with the sequence's `ship` filled in (`with_ship`), and its final state is kept in `results`
(`done_parts()`), so whoever runs the sequence can read what each step did (e.g. a supplier's work: acquire, then
drop off). Templates of steps not started yet are its `pending_parts()`, so changes can reach them before they run.

Crash safety: the cursor moves in the step that consumes the finished step, so a step is never run twice; a step
interrupted by a crash resumes inside its own state.
"""
from enum import StrEnum
from typing import Any, ClassVar, Literal

from pydantic import SerializeAsAny, field_validator

from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.parts import load_states, with_ship
from runtime.state import BaseState, ChildFailed, Status, finished_sub


class SequenceBase(BaseState):
    NEXT_PHASE: ClassVar[str] = "NEXT"  # run the step at `cursor` (or finish)
    DONE_PHASE: ClassVar[str] = "DONE_STEP"  # consume the finished step
    KEEP_RESULTS: ClassVar[bool] = True

    cursor: int = 0
    results: list[SerializeAsAny[BaseState]] = []  # finished steps' final states (if KEEP_RESULTS)

    @field_validator("results", mode="before")
    @classmethod
    def _load_results(cls, value: Any) -> Any:
        return load_states(value)

    def step_count(self) -> int:
        raise NotImplementedError

    def build_step(self, index: int) -> BaseState:
        raise NotImplementedError

    def step_done(self, done: BaseState) -> None:
        pass

    def step_failed(self, failed: BaseState) -> Outcome:
        raise ChildFailed(f"step {self.cursor} ({failed.kind}) {failed.status.lower()}: {failed.last_error}")

    def before_step(self, ctx: StepContext) -> Outcome:
        return None

    def done_parts(self) -> list[BaseState]:
        return list(self.results)

    def phase_named(self, name: str) -> StrEnum:
        return type(self.phase)(name)


def next_step(s: SequenceBase, ctx: StepContext) -> Outcome:
    """Start the step at the cursor, or finish."""
    wait = s.before_step(ctx)
    if wait is not None:
        return wait
    if s.cursor >= s.step_count():
        return None
    return Call(s.build_step(s.cursor), then=s.phase_named(s.DONE_PHASE))


async def sequence_next(s: SequenceBase, ctx: StepContext) -> Outcome:
    return next_step(s, ctx)


async def sequence_done_step(s: SequenceBase, ctx: StepContext) -> Outcome:
    done = finished_sub(s, BaseState, allow_failed=True)
    if done.status is not Status.DONE:
        return s.step_failed(done)
    s.step_done(done)
    if s.KEEP_RESULTS:
        s.results.append(done)
    s.cursor += 1
    return next_step(s, ctx)


# --- the plain SequenceActor ------------------------------------------------------------------------------------------

class SequencePhase(StrEnum):
    NEXT = "NEXT"
    DONE_STEP = "DONE_STEP"


class SequenceState(SequenceBase):
    kind: Literal["sequence"] = "sequence"
    phase: SequencePhase = SequencePhase.NEXT

    ship: str | None = None
    ahead: bool = False  # large-hold work: its requests go ahead of the many small traders (Priority.AHEAD)
    steps: list[SerializeAsAny[BaseState]]

    @field_validator("steps", mode="before")
    @classmethod
    def _load_steps(cls, value: Any) -> Any:
        return load_states(value)

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)} if self.ship is not None else set()

    def step_count(self) -> int:
        return len(self.steps)

    def build_step(self, index: int) -> BaseState:
        return with_ship(self.steps[index], self.ship)

    def pending_parts(self) -> list[BaseState]:
        running = self.sub is not None and not self.sub.finished
        return list(self.steps[self.cursor + (1 if running else 0):])


class SequenceActor(Actor[SequenceState]):
    State = SequenceState
    steps = {SequencePhase.NEXT: sequence_next, SequencePhase.DONE_STEP: sequence_done_step}
    priority = Priority.INCOME

    @classmethod
    def priority_for(cls, state: SequenceState) -> int:
        return Priority.AHEAD if state.ahead else cls.priority

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)
