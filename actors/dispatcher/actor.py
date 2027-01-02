"""DispatcherActor: scan the fleet, plan the assignments, start them."""
from datetime import datetime, timedelta

from actors.dispatcher import execute
from actors.dispatcher.assign import _park, _record_operations, _settle, _supervisor, log
from actors.dispatcher.choose import Chosen, choose
from actors.dispatcher.fill import settle_targets
from actors.dispatcher.policy import Assignment, DispatcherPhase, DispatcherState
from actors.fetch import FetchShipsState
from actors.jobs import JobContext, ShipInfo
from actors.multi_ship import MultiShipState
from actors.operations import Origin, note
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.events import EventType
from runtime.leases import LeaseConflict
from runtime.state import BaseState, Status, finished_sub
from runtime.supervisor import Supervisor


async def scan(s: DispatcherState, ctx: StepContext) -> Outcome:
    age = s.policy.fleet_max_age_seconds
    return Call(FetchShipsState(max_age=timedelta(seconds=age) if age else None), then=DispatcherPhase.PLAN)


async def plan(s: DispatcherState, ctx: StepContext) -> Outcome:
    supervisor, now = _supervisor(ctx), ctx.clock.now()
    if s.sub is not None:  # back from a scan
        _see_scan(s, finished_sub(s, FetchShipsState, allow_failed=True), now)
    _settle(s, supervisor, now)
    if ctx.budget is not None:  # claims of actors that no longer run (a crash) give their credits back
        ctx.budget.sweep({state.actor_id for state in supervisor.running()})
    _record_operations(s, supervisor, now)
    settle_targets(s, supervisor, now)
    if s.scan_error is None:
        choice = choose(s, supervisor, JobContext(now=now, cache=ctx.cache, leases=supervisor.leases.snapshot(),
                                          refused=s.refused))
        if choice is not None:
            _stage(s, choice)
            return DispatcherPhase.START
    _park(s, now)
    return DispatcherPhase.SCAN


def _see_scan(s: DispatcherState, fetch: FetchShipsState, now: datetime) -> None:
    if fetch.status is Status.DONE:
        s.ships = {ship.symbol: ShipInfo.from_ship(ship).landed(now) for ship in fetch.result}
        s.scanned_at, s.scan_error = now, None  # a cached list is current (write-back), however old its read
    else:
        s.scan_error = fetch.last_error


def _stage(s: DispatcherState, choice: Chosen) -> None:
    """Store PLAN's choice for START: a job (with its rule), a join, or a target's purchase."""
    s.pending_ship, s.pending_job, s.pending = choice.ship, choice.job, choice.state
    s.pending_rule, s.pending_join, s.pending_target = choice.rule, choice.join, choice.target


async def start(s: DispatcherState, ctx: StepContext) -> Outcome:
    supervisor, now = _supervisor(ctx), ctx.clock.now()
    if s.pending_join is not None:
        await execute.join(s, supervisor, now)
    elif s.pending_target is not None:
        execute.order(s, supervisor)
    else:
        _start_job(s, supervisor, now)
    s.pending = s.pending_ship = s.pending_job = s.pending_rule = s.pending_join = s.pending_target = None
    return DispatcherPhase.PLAN


def _start_job(s: DispatcherState, supervisor: Supervisor, now) -> None:
    job, ship = s.pending, s.pending_ship
    if _started(s, supervisor, job, ship):
        if not isinstance(job, MultiShipState):  # a pool's ships come and go: its leases keep them
            s.assignments[ship] = Assignment(actor_id=job.actor_id, job=s.pending_job, started_at=now)
        note(s.operations, job, now, origin=Origin(by="rule", rule_id=s.pending_rule), job=s.pending_job)


def _started(s: DispatcherState, supervisor: Supervisor, job: BaseState, ship: str) -> bool:
    """Start the job (unless it already was, before a crash); False if its ship was taken since PLAN."""
    if supervisor.get(job.actor_id) is not None:
        return True
    try:
        supervisor.add(job)
    except LeaseConflict as error:  # e.g. by a manual command: choose again
        log.info("dispatcher: %s for %s not started: %s", s.pending_job, ship, error)
        return False
    supervisor.emit(EventType.JOB_STARTED, s, detail={"ship": ship, "job": s.pending_job,
                                                      "job_actor_id": job.actor_id, "job_kind": job.kind})
    return True


class DispatcherActor(Actor[DispatcherState]):
    State = DispatcherState
    steps = {DispatcherPhase.SCAN: scan, DispatcherPhase.PLAN: plan, DispatcherPhase.START: start}
    priority = Priority.INCOME  # one cheap read that puts idle ships to work
    max_failures = 1_000_000  # long-running: a failing step backs off (up to 60 s) but never gives up
