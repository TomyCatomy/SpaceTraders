"""Choosing a job for each idle ship and starting it, with backoff for ships whose jobs fail."""
import dataclasses
import logging
from datetime import datetime, timedelta

from actors.dispatcher.policy import SCAN_RETRY, Assignment, DispatcherState, JobRule, job_backoff
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.operations import adopt, refresh
from runtime.actor import StepContext, actor_for
from runtime.events import EventType
from runtime.leases import ship_lease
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
        _back_off(s, supervisor, ship, assignment, now)
    elif job.status is Status.CANCELLED and ship not in s.held:
        s.held.append(ship)
        supervisor.emit(EventType.SHIP_HELD, s, detail={"ship": ship, "job": assignment.job,
                                                        "job_actor_id": assignment.actor_id})


def _back_off(s: DispatcherState, supervisor: Supervisor, ship: str, assignment: Assignment, now: datetime) -> None:
    failures = s.job_failures[ship] = s.job_failures.get(ship, 0) + 1
    s.retry_after[ship] = now + job_backoff(failures)
    supervisor.emit(EventType.SHIP_BACKOFF, s, detail={
        "ship": ship, "job": assignment.job, "job_actor_id": assignment.actor_id, "failures": failures,
        "retry_after": s.retry_after[ship].isoformat(), "outcome": s.last_outcome[ship]})


def _choose(s: DispatcherState, supervisor: Supervisor, context: JobContext) -> tuple[str, str, BaseState] | None:
    """The first idle ship that a rule gives a job: (ship, job kind, job state)."""
    if not s.policy.enabled:
        return None
    idle = _idle(s, supervisor.leases.snapshot(), context.now, _unseen(s, supervisor.running()))
    context = dataclasses.replace(context, idle_ships=idle, running_states=supervisor.running)
    jobs = ((symbol, rule.job, _build(rule, ship, context)) for symbol, ship in idle.items()
            for rule in s.policy.rules if rule.matches(ship))
    return next((choice for choice in jobs if choice[2] is not None), None)


def _idle(s: DispatcherState, leased: dict[str, list[str]], now: datetime,
          unseen: frozenset[str] = frozenset()) -> dict[str, ShipInfo]:
    """Ships no actor holds, not assigned, reserved, held, backing off or perhaps just bought for someone."""
    return {symbol: ship for symbol, ship in sorted(s.ships.items())
            if not (ship_lease(symbol) in leased or symbol in s.assignments or symbol in s.policy.reserved
                    or symbol in s.held or s.retry_after.get(symbol, now) > now or symbol in unseen)}


def _unseen(s: DispatcherState, running: list[BaseState]) -> frozenset[str]:
    """Ships a running actor may own without having seen them yet (`known_fleet`: a purchase for someone whose
    response may be lost): left alone until it has listed them, and claimed them if they are its own."""
    known = [fleet for state in running if (fleet := state.known_fleet()) is not None]
    return frozenset(symbol for symbol in s.ships if any(symbol not in fleet for fleet in known))


def _build(rule: JobRule, ship: ShipInfo, context: JobContext) -> BaseState | None:
    try:
        job = JOBS.get(rule.job).build(ship, rule.params, context)
    except Exception:  # noqa: BLE001 - a bad rule or factory must not stop the dispatcher
        log.exception("dispatcher: job %s failed to build for %s", rule.job, ship.symbol)
        return None
    return job if job is not None and _runnable(rule, ship, job) else None


def _runnable(rule: JobRule, ship: ShipInfo, job: BaseState) -> bool:
    """The job claims the ship and has an actor."""
    if ship_lease(ship.symbol) not in job.tree_claims():
        log.error("dispatcher: job %s for %s does not claim the ship; not started", rule.job, ship.symbol)
        return False
    try:
        actor_for(job)
    except LookupError:
        log.error("dispatcher: job %s built a state of kind %s, which has no actor", rule.job, job.kind)
        return False
    return True


def _park(s: DispatcherState, now: datetime) -> None:
    """Wait for a nudge, a rescan, the end of a ship's backoff, or a retry after a failed scan, whichever is first."""
    deadlines = [t for t in s.retry_after.values() if t > now]
    if s.policy.rescan_seconds is not None:
        deadlines.append(now + timedelta(seconds=s.policy.rescan_seconds))
    if s.scan_error is not None:
        deadlines.append(now + SCAN_RETRY)
    s.busy_until = min(deadlines, default=None)
    s.awaiting_nudge = True
