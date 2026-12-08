"""The pool actors: one copy of the template per ship; and how a copy is released."""
import asyncio
from dataclasses import dataclass

from actors.cyclical import CyclicalState, request_stop
from actors.multi_ship.state import CyclicalMultiShipState, MultiShipState, PoolPhase
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Outcome, Spawn, StepContext
from runtime.state import BaseState, ChildFailed, Status, cancel_tree, newly_finished_children, running_children
from runtime.supervisor import Supervisor


def _ship_of(s: MultiShipState, child_id: str) -> str | None:
    return next((ship for ship, running in s.running.items() if running == child_id), None)


def _due(s: MultiShipState) -> list[str]:
    """Ships that have not run their copy yet."""
    return [ship for ship in s.ships if ship not in s.running and ship not in s.outcomes]


async def pool_run(s: MultiShipState, ctx: StepContext) -> Outcome:
    for child in newly_finished_children(s, BaseState, allow_failed=True):
        _copy_ended(s, child)
    due = _due(s)
    copies = [s.build_copy(ship) for ship in due]
    for ship, copy in zip(due, copies):
        s.running[ship] = copy.actor_id
    if not copies and not running_children(s):  # every copy has ended
        return PoolPhase.END
    s.awaiting_nudge = True  # ships added between steps wake the pool (MultiShipControl nudges it)
    return Spawn(copies, then=PoolPhase.RUN, wait="any") if copies else PoolPhase.RUN


def _copy_ended(s: MultiShipState, child: BaseState) -> None:
    """Record a finished copy's outcome; a removed ship's copy is only forgotten."""
    if s.dropped.pop(child.actor_id, None) is not None:
        return
    ship = _ship_of(s, child.actor_id)
    if ship is not None:
        del s.running[ship]
        s.completed += child.status is Status.DONE
        s.outcomes[ship] = "DONE" if child.status is Status.DONE else f"{child.status}: {child.last_error}"


async def pool_end(s: MultiShipState, ctx: StepContext) -> Outcome:
    failed = {ship: outcome for ship, outcome in s.outcomes.items() if outcome != "DONE"}
    if failed:
        raise ChildFailed("; ".join(f"{ship}: {outcome}" for ship, outcome in failed.items()))
    return None


async def reconcile_pool(s: MultiShipState, ctx: StepContext) -> None:
    """Wait for nudges again (a reconcile clears `awaiting_nudge`), but look at once if a ship added just before a
    crash has no copy yet. Release again the copies of removed ships that a crash may have left
    running (their ships left the pool, so nothing else stops them)."""
    if _due(s):
        s.busy_until = ctx.clock.now()
    s.awaiting_nudge = True
    if s.dropped and ctx.supervisor is not None:
        await asyncio.gather(*(release_copy(ctx.supervisor, copy, allow, wait=False)
                               for copy, allow in list(s.dropped.items())))


class MultiShipActor(Actor[MultiShipState]):
    """Steps only spawn (the copies make the requests); reconcile finishes removals."""
    State = MultiShipState
    steps = {PoolPhase.RUN: pool_run, PoolPhase.END: pool_end}
    priority = Priority.INCOME
    reconcile = staticmethod(reconcile_pool)

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)


class CyclicalMultiShipActor(MultiShipActor):
    State = CyclicalMultiShipState


async def release_copy(supervisor: Supervisor, copy_id: str, allow_finish_task: bool, wait: bool = True) -> None:
    """
    Stop the copy of a removed ship: with `allow_finish_task`, a cyclical copy in the middle of its task finishes the
    task and ends there (`request_stop`); any other is cancelled (its own spawned actors too). Decided in one change
    of the copy's state, between two of its steps. Returns once it has stopped, or with `wait=False` and a task
    finishing, at once.
    """
    release = _Release(allow_finish_task)
    try:
        await supervisor.update(copy_id, release.decide)
    except KeyError:
        return  # no such row: nothing to stop
    if release.finishing and not wait:
        return
    await supervisor.wait(copy_id)  # until its task has ended and its lease is released
    if not release.finishing:
        await asyncio.gather(*(supervisor.cancel(child) for child in supervisor.store.children_of(copy_id)))


@dataclass
class _Release:
    """The change that stops a copy; `finishing` tells whether it was left to finish its task."""
    allow_finish_task: bool
    finishing: bool = False

    def decide(self, state: BaseState) -> None:
        if state.finished:
            return
        if self.allow_finish_task and isinstance(state, CyclicalState) and state.in_task():
            request_stop(state)
            self.finishing = True
        else:
            cancel_tree(state)
