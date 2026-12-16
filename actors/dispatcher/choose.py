"""PLAN's choice: a target's shortfall first, then the rules, for each idle ship (also the preview's dry run)."""
import dataclasses
import logging
from datetime import datetime, timedelta

from actors.automation import Rule, Start
from actors.dispatcher.chosen import Chosen, Decision
from actors.dispatcher.fill import fill_target
from actors.dispatcher.join import find_join
from actors.dispatcher.policy import DispatcherState, JoinChoice
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.multi_ship import MultiShipState, ShipPrerequisites
from actors.operations import OPERATION_KINDS, check_limits
from runtime.actor import actor_for
from runtime.control import Conflict
from runtime.leases import ship_lease
from runtime.state import BaseState
from runtime.supervisor import Supervisor

log = logging.getLogger(__name__)


def choose(s: DispatcherState, supervisor: Supervisor, context: JobContext) -> Chosen | None:
    """The target shortfall to fill, else the first idle ship that a rule acts on."""
    if not s.policy.enabled:
        return None
    idle = _idle(s, supervisor.leases.snapshot(), context.now, _unseen(s, supervisor.running()))
    context = dataclasses.replace(context, idle_ships=idle, running_states=supervisor.running)
    filling = fill_target(s, supervisor, idle, context.now)
    if filling is not None:
        return filling
    return next((d.chosen for d in decisions(s, supervisor, context) if d.chosen is not None), None)


def decisions(s: DispatcherState, supervisor: Supervisor, context: JobContext):
    """One `Decision` per idle ship (`context.idle_ships`), in ship order."""
    return (_decide(s, supervisor, ship, context) for ship in context.idle_ships.values())


def _idle(s: DispatcherState, leased: dict[str, list[str]], now: datetime,
          unseen: frozenset[str] = frozenset()) -> dict[str, ShipInfo]:
    """Ships no actor holds, not assigned, held, backing off or perhaps just bought for someone."""
    return {symbol: ship for symbol, ship in sorted(s.ships.items())
            if not (ship_lease(symbol) in leased or symbol in s.assignments
                    or symbol in s.held or s.retry_after.get(symbol, now) > now or symbol in unseen)}


def _unseen(s: DispatcherState, running: list[BaseState]) -> frozenset[str]:
    """Ships a running actor may own without having seen them yet (`known_fleet`: a purchase for someone whose
    response may be lost): left alone until it has listed them, and claimed them if they are its own."""
    known = [fleet for state in running if (fleet := state.known_fleet()) is not None]
    return frozenset(symbol for symbol in s.ships if any(symbol not in fleet for fleet in known))


def _decide(s: DispatcherState, supervisor: Supervisor, ship: ShipInfo, context: JobContext) -> Decision:
    matched = False
    for rule in (r for r in s.policy.rules if r.enabled and r.matches(ship)):
        matched = True
        if rule.do.hold:
            return Decision(ship.symbol, "hold", rule.id)
        if (chosen := _act(s, supervisor, rule, ship, context)) is not None:
            return Decision(ship.symbol, "join" if chosen.join else "start", rule.id, chosen=chosen)
    return Decision(ship.symbol, "decline" if matched else "no_match")


def _act(s: DispatcherState, supervisor: Supervisor, rule: Rule, ship: ShipInfo, context: JobContext
         ) -> Chosen | None:
    if rule.do.join is not None:
        found = find_join(s, supervisor, rule, ship)
        if found is not None:
            return Chosen(join=JoinChoice(ship=ship.symbol, operation=found[0], role=found[1], rule=rule.id))
    start = rule.do.start or rule.do.else_start
    if start is None or _over_limits(s, rule, context.now):
        return None
    job = _build(rule, start, ship, context)
    if job is None or not _may_start(s, supervisor, job):
        return None
    return Chosen(ship=ship.symbol, job=start.kind, state=job, rule=rule.id)


def _over_limits(s: DispatcherState, rule: Rule, now: datetime) -> bool:
    """The rule's `max_operations` / `max_per_hour` against the operations whose origin names it."""
    made = [r for r in s.operations.values() if r.origin.rule_id == rule.id]
    limits = rule.limits
    if limits.max_operations is not None and sum(not r.finished for r in made) >= limits.max_operations:
        return True
    hour = now - timedelta(hours=1)
    return limits.max_per_hour is not None and sum(r.started_at is not None and r.started_at >= hour
                                                   for r in made) >= limits.max_per_hour


def _may_start(s: DispatcherState, supervisor: Supervisor, job: BaseState) -> bool:
    """The start passes the kind's limits like `POST /operations` (`limit_one_running`, `limit_one_per_site`)."""
    try:
        check_limits(job, supervisor.running(), s.starts, getattr(supervisor.ctx.cache, "reader", None))
    except Conflict as error:
        log.debug("dispatcher: %s not started by a rule: %s", job.kind, error)
        return False
    return True


def _build(rule: Rule, start: Start, ship: ShipInfo, context: JobContext) -> BaseState | None:
    try:
        job = JOBS.get(start.kind).build(ship, start.params, context)
    except Exception:  # noqa: BLE001 - a bad rule or factory must not stop the dispatcher
        log.exception("dispatcher: job %s failed to build for %s", start.kind, ship.symbol)
        return None
    job = _pooled(start, ship, job) if job is not None and start.pool else job
    return job if job is not None and _runnable(rule, ship, job) else None


def _pooled(start: Start, ship: ShipInfo, job: BaseState) -> BaseState | None:
    """The job as the pool of copies `POST /operations` makes for the kind (None: the kind has no pool)."""
    kind = OPERATION_KINDS.get(start.kind)
    if kind is None or kind.run_mode != "copies":
        log.error("dispatcher: kind %s runs no pool; a rule's `pool` start is skipped", start.kind)
        return None
    role = next(iter(kind.roles.values()))
    return MultiShipState(template=job, prerequisites=ShipPrerequisites.model_validate(role.prerequisites),
                          ships=[ship.symbol])


def _runnable(rule: Rule, ship: ShipInfo, job: BaseState) -> bool:
    """The job claims the ship and has an actor."""
    if ship_lease(ship.symbol) not in job.tree_claims():
        log.error("dispatcher: job %s for %s does not claim the ship; not started", job.kind, ship.symbol)
        return False
    try:
        actor_for(job)
    except LookupError:
        log.error("dispatcher: rule %s built a state of kind %s, which has no actor", rule.id, job.kind)
        return False
    return True
