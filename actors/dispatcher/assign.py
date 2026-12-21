"""Choosing a job for each idle ship and starting it, with backoff for ships whose jobs fail."""
import logging
from datetime import datetime, timedelta

from actors.dispatcher.order_notes import note_orders
from actors.dispatcher.policy import SCAN_RETRY, Assignment, DispatcherState, job_backoff
from actors.operations import adopt, refresh
from client.errors import PERMANENT_ERROR_CODES
from runtime.actor import StepContext
from runtime.events import EventType
from runtime.parts import history
from runtime.state import BaseState, Status
from runtime.store_queries import finished_since
from runtime.supervisor import Supervisor

log = logging.getLogger(__name__)


def _supervisor(ctx: StepContext) -> Supervisor:
    if ctx.supervisor is None:
        raise RuntimeError("the dispatcher needs a Supervisor (StepContext.supervisor)")
    return ctx.supervisor


def _settle(s: DispatcherState, supervisor: Supervisor, now: datetime) -> None:
    """Forget assignments whose job has finished, and learn from how it ended."""
    for ship, assignment in list(s.assignments.items()):
        job = supervisor.get(assignment.actor_id)
        if job is None or job.finished:
            del s.assignments[ship]
        if job is not None and job.finished:  # None: deleted with Supervisor.remove()
            _learn_outcome(s, supervisor, ship, assignment, job, now)


def _record_operations(s: DispatcherState, supervisor: Supervisor, now: datetime) -> None:
    """Keep the operation records current: one for every finished top-level actor saved since the last scan (all of
    them at the first, which backfills), one for each running actor that has none, and the unfinished ones' changes."""
    finished, s.operations_cursor = finished_since(supervisor.store.engine, s.operations_cursor)
    adopt(s.operations, [state for state, _ in finished], now, {state.actor_id: at for state, at in finished})
    refresh(s.operations, supervisor.running(), supervisor.get, now)
    note_orders(s, supervisor)
    s.operation_orders = {i: live for i, orders in s.operation_orders.items()
                          if (live := [o for o in orders if (a := supervisor.get(o)) is not None and not a.finished])
                          and i in s.operations and not s.operations[i].finished}


def _learn_outcome(s: DispatcherState, supervisor: Supervisor, ship: str, assignment: Assignment, job: BaseState,
                   now: datetime) -> None:
    s.last_outcome[ship] = f"{assignment.job} {job.status.value}" + (f": {job.last_error}" if job.last_error else "")
    if job.status is Status.DONE:
        s.job_failures.pop(ship, None)
        s.retry_after.pop(ship, None)
    elif job.status is Status.FAILED:
        _remember_refusals(s, assignment.job, job)
        _back_off(s, supervisor, ship, assignment, now)
    elif job.status is Status.CANCELLED and ship not in s.held:
        s.held.append(ship)
        supervisor.emit(EventType.SHIP_HELD, s, detail={"ship": ship, "job": assignment.job,
                                                        "job_actor_id": assignment.actor_id})


def _remember_refusals(s: DispatcherState, name: str, job: BaseState) -> None:
    """A target (waypoint) a failed job was refused for good (a permanent API error, or unreachable) is skipped from
    now on by the jobs that choose their own targets (`JobContext.refused`)."""
    for node in [job, *history(job)]:
        text = (node.last_error or "").lower()
        refused = node.error_code in PERMANENT_ERROR_CODES or "unreachable" in text or "norouteerror" in text
        target = getattr(node, "waypoint", None)
        if node.status is Status.FAILED and refused and target and target not in s.refused.get(name, []):
            s.refused[name] = [*s.refused.get(name, []), target]


def _back_off(s: DispatcherState, supervisor: Supervisor, ship: str, assignment: Assignment, now: datetime) -> None:
    failures = s.job_failures[ship] = s.job_failures.get(ship, 0) + 1
    s.retry_after[ship] = now + job_backoff(failures)
    supervisor.emit(EventType.SHIP_BACKOFF, s, detail={
        "ship": ship, "job": assignment.job, "job_actor_id": assignment.actor_id, "failures": failures,
        "retry_after": s.retry_after[ship].isoformat(), "outcome": s.last_outcome[ship]})


def _park(s: DispatcherState, now: datetime) -> None:
    """Wait for a nudge, a rescan, the end of a ship's backoff, or a retry after a failed scan, whichever is first."""
    deadlines = [t for t in s.retry_after.values() if t > now]
    if s.policy.rescan_seconds is not None:
        deadlines.append(now + timedelta(seconds=s.policy.rescan_seconds))
    if s.scan_error is not None:
        deadlines.append(now + SCAN_RETRY)
    s.busy_until = min(deadlines, default=None)
    s.awaiting_nudge = True
