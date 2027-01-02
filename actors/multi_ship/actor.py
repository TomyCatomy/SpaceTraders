"""The pool actors: one copy of the template per ship (a copy is released in actors/members/release.py)."""
import asyncio
from datetime import datetime

from actors.members.release import release_copy
from actors.multi_ship.state import NO_WORK_RERUN, CyclicalMultiShipState, MultiShipState, PoolPhase
from client.errors import INSUFFICIENT_CREDITS, is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Outcome, Spawn, StepContext
from runtime.state import BaseState, ChildFailed, Status, newly_finished_children, running_children


def _ship_of(s: MultiShipState, child_id: str) -> str | None:
    return next((ship for ship, running in s.running.items() if running == child_id), None)


def _due(s: MultiShipState, now: datetime) -> list[str]:
    """Ships that have not run their copy yet, or whose rerun is due."""
    return [ship for ship in s.ships if ship not in s.running and ship not in s.outcomes
            and s.reruns.get(ship, now) <= now]


async def pool_run(s: MultiShipState, ctx: StepContext) -> Outcome:
    now = ctx.clock.now()
    for child in newly_finished_children(s, BaseState, allow_failed=True):
        _copy_ended(s, child, now)
    due = _due(s, now)
    copies = [s.build_copy(ship) for ship in due]
    for ship, copy in zip(due, copies):
        s.running[ship] = copy.actor_id
        s.reruns.pop(ship, None)
    if not copies and not running_children(s) and not s.reruns and not s.lent:  # nothing runs or will come back
        return PoolPhase.END
    s.awaiting_nudge = True  # ships added (or given back) between steps wake the pool (MultiShipControl nudges it)
    s.busy_until = min(s.reruns.values(), default=None)  # and the next rerun
    return Spawn(copies, then=PoolPhase.RUN, wait="any") if copies else PoolPhase.RUN


def _copy_ended(s: MultiShipState, child: BaseState, now: datetime) -> None:
    """Record a finished copy's outcome, or its rerun (out of work or credits); a removed one's is forgotten."""
    if s.dropped.pop(child.actor_id, None) is not None:
        return
    ship = _ship_of(s, child.actor_id)
    if ship is None:
        return
    del s.running[ship]
    s.completed += child.status is Status.DONE
    if child.status is Status.DONE and child.out_of_work() or _short_of_credits(child):
        s.reruns[ship] = now + NO_WORK_RERUN
    else:
        s.outcomes[ship] = "DONE" if child.status is Status.DONE else f"{child.status}: {child.last_error}"


def _short_of_credits(child: BaseState) -> bool:
    """Failed on a purchase the credits did not cover: that passes, so the ship is not parked for good."""
    return child.status is Status.FAILED and any(n.error_code == INSUFFICIENT_CREDITS for n in child.walk())


async def pool_end(s: MultiShipState, ctx: StepContext) -> Outcome:
    failed = {ship: outcome for ship, outcome in s.outcomes.items() if outcome != "DONE"}
    if failed:
        raise ChildFailed("; ".join(f"{ship}: {outcome}" for ship, outcome in failed.items()))
    return None


async def reconcile_pool(s: MultiShipState, ctx: StepContext) -> None:
    """Wait for nudges again (a reconcile clears `awaiting_nudge`), but look at once if a ship added just before a
    crash has no copy yet (else at the next rerun). Release again the copies of removed ships that a crash may have left
    running (their ships left the pool, so nothing else stops them)."""
    now = ctx.clock.now()
    s.busy_until = now if _due(s, now) else min(s.reruns.values(), default=None)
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
