"""Test actors for the stalled view: one that loops without progress, one that gets on."""
import asyncio
from datetime import timedelta
from enum import StrEnum
from typing import ClassVar, Literal

from runtime.actor import Actor, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState
from runtime.supervisor import Supervisor

POLL = timedelta(minutes=1)


class LoopPhase(StrEnum):
    WAIT = "WAIT"
    CHECK = "CHECK"


class LoopState(BaseState):
    """Alternates WAIT and CHECK with busy_until re-armed (`polls` is not progress); parks after `rounds` steps,
    without changing anything that counts."""
    kind: Literal["test_stall_loop"] = "test_stall_loop"
    phase: LoopPhase = LoopPhase.WAIT
    ship: str | None = None
    rounds: int = 40
    alternate: bool = True  # False: WAIT, WAIT, ... (one phase repeated)
    polls: int = 0
    progress_ignores: ClassVar[frozenset[str]] = frozenset({"polls"})

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)} if self.ship else set()

    def progress_note(self) -> str | None:
        return "waiting for a price"


async def loop_step(s: LoopState, ctx: StepContext) -> Outcome:
    s.polls += 1
    if s.polls >= s.rounds:
        s.awaiting_nudge = True
        return s.phase
    s.busy_until = ctx.clock.now() + POLL
    return LoopPhase.CHECK if s.alternate and s.phase is LoopPhase.WAIT else LoopPhase.WAIT


class LoopActor(Actor[LoopState]):
    State = LoopState
    steps = {LoopPhase.WAIT: loop_step, LoopPhase.CHECK: loop_step}


class AdvancePhase(StrEnum):
    WORK = "WORK"


class AdvanceState(BaseState):
    """The same phase every step, but `done` grows: progress. Parks after `rounds` steps."""
    kind: Literal["test_stall_advance"] = "test_stall_advance"
    phase: AdvancePhase = AdvancePhase.WORK
    rounds: int = 40
    done: int = 0


async def advance_step(s: AdvanceState, ctx: StepContext) -> Outcome:
    s.done += 1
    if s.done >= s.rounds:
        s.awaiting_nudge = True
    else:
        s.busy_until = ctx.clock.now() + POLL
    return AdvancePhase.WORK


class AdvanceActor(Actor[AdvanceState]):
    State = AdvanceState
    steps = {AdvancePhase.WORK: advance_step}


async def until_parked(supervisor: Supervisor, actor_ids: list[str], limit: int = 5000) -> None:
    for _ in range(limit):
        if all(supervisor.is_parked(a) for a in actor_ids):
            return
        await asyncio.sleep(0)
    raise AssertionError(f"not parked: {[(a['kind'], a['phase']) for a in supervisor.snapshot()]}")
