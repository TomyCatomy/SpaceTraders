"""
The dispatcher: keeps the agent's ships busy according to a policy, and is the control point for front ends.

Two parts:

- `DispatcherState` / `DispatcherActor`: a persistent top-level actor, so its policy and what it has assigned
  survive restarts and every API call it makes follows the actor rules (crash replay, step lint). It loops:
  SCAN (`Call` FetchShips) -> PLAN (settle finished jobs, pick one idle ship and build its job) -> START (start that
  job as a top-level actor) -> PLAN ... until no idle ship gets a job; then it parks in SCAN with `awaiting_nudge`
  until something frees a ship (any actor that held a lease finishes), the policy changes, or `rescan_seconds`
  passes. It never busy-polls.
- `Dispatcher`: the long-running domain object a front end holds (`DispatcherControl`, runtime/control.py). It owns
  no loop of its own: it starts or finds the dispatcher actor, turns finish events into nudges, and carries out
  commands through the Supervisor. It knows nothing about who calls it.

An idle ship is one no actor holds a lease on (paused actors keep theirs), that is not `reserved` by the policy,
not `held` (its dispatcher job was cancelled) and not backing off after its jobs failed. Policy rules are tried in
order; the first whose filters match and whose job factory returns a state wins (actors/jobs.py).

Events (runtime/events.py): besides the usual actor events, it publishes `dispatcher.job_started` when START starts a
job, `dispatcher.ship_backoff` when a job failed and the ship waits, and `dispatcher.ship_held` when a job was
cancelled. They are published from inside its steps, so they are informational (a discarded step may repeat one).

Crash safety: which ships are busy is never taken from the dispatcher's own state but from the leases, so a job
started just before a crash is seen as busy afterwards. A job is chosen in one step (PLAN: stored as `pending`) and
started in the next (START), which does not start it again if its row already exists; so no job is started twice.
"""
import dataclasses
import logging
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, SerializeAsAny, ValidationError, field_validator

from actors.fetch import FetchShipsState
from actors.jobs import JOBS, JobContext, JobRegistry, ShipInfo
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext, actor_for
from runtime.control import CommandResult, Conflict, ErrorKind, SetPolicy, StartActor, SupervisorControl
from runtime.events import EventType
from runtime.leases import LeaseConflict, ship_lease
from runtime.state import BaseState, Status, finished_sub, state_from_dict
from runtime.supervisor import Supervisor

log = logging.getLogger(__name__)

SCAN_RETRY = timedelta(seconds=60)  # after a failed scan
MAX_JOB_BACKOFF = timedelta(hours=1)


def job_backoff(failures: int) -> timedelta:
    """How long a ship waits for a new job after `failures` consecutive failed ones: 1 min, 2, 4, ... 1 h."""
    return min(MAX_JOB_BACKOFF, timedelta(minutes=2 ** (failures - 1)))


# --- policy ----------------------------------------------------------------------------------------------------

class JobRule(BaseModel):
    """Run job kind `job` on ships matching every given filter (an empty filter matches any ship)."""
    job: str
    roles: list[str] = []  # registration roles, e.g. ["HAULER", "COMMAND"]
    frames: list[str] = []  # frame symbols, e.g. ["FRAME_PROBE"]
    ships: list[str] = []  # ship symbols
    params: dict[str, Any] = {}  # passed to the job factory

    def matches(self, ship: ShipInfo) -> bool:
        return ((not self.roles or ship.role in self.roles) and (not self.frames or ship.frame in self.frames)
                and (not self.ships or ship.symbol in self.ships))


class DispatcherPolicy(BaseModel):
    """What the dispatcher does; set with the SetPolicy command (the whole policy each time)."""
    enabled: bool = True  # False: start no jobs (running ones go on)
    rules: list[JobRule] = []  # tried in order for each idle ship
    reserved: list[str] = []  # ships the dispatcher never assigns (left for manual commands)
    rescan_seconds: float | None = Field(default=600, gt=0)  # also rescan this often; None: only on events

    def check_jobs(self, registry: JobRegistry) -> None:
        unknown = sorted({rule.job for rule in self.rules if rule.job not in registry})
        if unknown:
            raise ValueError(f"unknown job kind(s) {unknown}")


class Assignment(BaseModel):
    actor_id: str
    job: str
    started_at: datetime


# --- the actor -------------------------------------------------------------------------------------------------

class DispatcherPhase(StrEnum):
    SCAN = "SCAN"  # fetch every ship (parked here between rounds)
    PLAN = "PLAN"  # read them; settle finished jobs; choose the next job, if any
    START = "START"  # start the chosen job


class DispatcherState(BaseState):
    kind: Literal["dispatcher"] = "dispatcher"
    phase: DispatcherPhase = DispatcherPhase.SCAN

    policy: DispatcherPolicy = DispatcherPolicy()
    ships: dict[str, ShipInfo] = {}  # as of the last scan
    scanned_at: datetime | None = None
    scan_error: str | None = None  # why the last scan failed, if it did

    assignments: dict[str, Assignment] = {}  # ship -> the job the dispatcher started for it, until it finishes
    job_failures: dict[str, int] = {}  # ship -> consecutive failed jobs
    retry_after: dict[str, datetime] = {}  # ship -> no new job before then (after a failed job)
    held: list[str] = []  # ships whose dispatcher job was cancelled: not reassigned until the next SetPolicy
    last_outcome: dict[str, str] = {}  # ship -> "<job> <status>: <error>" of its last finished dispatcher job

    pending: SerializeAsAny[BaseState] | None = None  # the job chosen by PLAN, started by START
    pending_ship: str | None = None
    pending_job: str | None = None

    @field_validator("pending", mode="before")
    @classmethod
    def _load_pending(cls, value: Any) -> Any:
        return state_from_dict(value) if isinstance(value, dict) else value


async def scan(s: DispatcherState, ctx: StepContext) -> Outcome:
    return Call(FetchShipsState(), then=DispatcherPhase.PLAN)


async def plan(s: DispatcherState, ctx: StepContext) -> Outcome:
    supervisor = _supervisor(ctx)
    now = ctx.clock.now()
    if s.sub is not None:  # back from a scan
        fetch = finished_sub(s, FetchShipsState, allow_failed=True)
        if fetch.status is Status.DONE:
            s.ships = {ship.symbol: ShipInfo.from_ship(ship) for ship in fetch.result}
            s.scanned_at, s.scan_error = fetch.fetched_at, None
        else:
            s.scan_error = fetch.last_error
    _settle(s, supervisor, now)
    if s.scan_error is None:
        choice = _choose(s, supervisor, JobContext(now=now, cache=ctx.cache, leases=supervisor.leases.snapshot()))
        if choice is not None:
            s.pending_ship, s.pending_job, s.pending = choice
            return DispatcherPhase.START
    _park(s, now)
    return DispatcherPhase.SCAN


async def start(s: DispatcherState, ctx: StepContext) -> Outcome:
    supervisor = _supervisor(ctx)
    job, ship = s.pending, s.pending_ship
    started = supervisor.get(job.actor_id) is not None  # already started before a crash
    if not started:
        try:
            supervisor.add(job)
            started = True
            supervisor.emit(EventType.JOB_STARTED, s, detail={"ship": ship, "job": s.pending_job,
                                                              "job_actor_id": job.actor_id, "job_kind": job.kind})
        except LeaseConflict as error:  # taken since PLAN (e.g. by a manual command): choose again
            log.info("dispatcher: %s for %s not started: %s", s.pending_job, ship, error)
    if started:
        s.assignments[ship] = Assignment(actor_id=job.actor_id, job=s.pending_job, started_at=ctx.clock.now())
    s.pending = s.pending_ship = s.pending_job = None
    return DispatcherPhase.PLAN


class DispatcherActor(Actor[DispatcherState]):
    State = DispatcherState
    steps = {DispatcherPhase.SCAN: scan, DispatcherPhase.PLAN: plan, DispatcherPhase.START: start}
    priority = Priority.INCOME  # one cheap read that puts idle ships to work
    max_failures = 1_000_000  # long-running: a failing step backs off (up to 60 s) but never gives up


def _supervisor(ctx: StepContext) -> Supervisor:
    if ctx.supervisor is None:
        raise RuntimeError("the dispatcher needs a Supervisor (StepContext.supervisor)")
    return ctx.supervisor


def _settle(s: DispatcherState, supervisor: Supervisor, now: datetime) -> None:
    """Forget assignments whose job has finished, and learn from how it ended."""
    for ship, assignment in list(s.assignments.items()):
        job = supervisor.get(assignment.actor_id)
        if job is not None and not job.finished:
            continue
        del s.assignments[ship]
        if job is None:  # deleted with Supervisor.remove()
            continue
        s.last_outcome[ship] = f"{assignment.job} {job.status.value}" + (f": {job.last_error}" if job.last_error
                                                                         else "")
        if job.status is Status.DONE:
            s.job_failures.pop(ship, None)
            s.retry_after.pop(ship, None)
        elif job.status is Status.FAILED:
            failures = s.job_failures[ship] = s.job_failures.get(ship, 0) + 1
            s.retry_after[ship] = now + job_backoff(failures)
            supervisor.emit(EventType.SHIP_BACKOFF, s, detail={
                "ship": ship, "job": assignment.job, "job_actor_id": assignment.actor_id, "failures": failures,
                "retry_after": s.retry_after[ship].isoformat(), "outcome": s.last_outcome[ship]})
        elif job.status is Status.CANCELLED and ship not in s.held:
            s.held.append(ship)
            supervisor.emit(EventType.SHIP_HELD, s, detail={"ship": ship, "job": assignment.job,
                                                            "job_actor_id": assignment.actor_id})


def _choose(s: DispatcherState, supervisor: Supervisor, context: JobContext) -> tuple[str, str, BaseState] | None:
    """The first idle ship that a rule gives a job: (ship, job kind, job state)."""
    now = context.now
    if not s.policy.enabled:
        return None
    leased = supervisor.leases.snapshot()
    idle = {symbol: ship for symbol, ship in sorted(s.ships.items())
            if not (ship_lease(symbol) in leased or symbol in s.assignments or symbol in s.policy.reserved
                    or symbol in s.held or s.retry_after.get(symbol, now) > now)}
    context = dataclasses.replace(context, idle_ships=idle, running_states=supervisor.running)
    for symbol, ship in idle.items():
        for rule in s.policy.rules:
            if not rule.matches(ship):
                continue
            job = _build(rule, ship, context)
            if job is not None:
                return symbol, rule.job, job
    return None


def _build(rule: JobRule, ship: ShipInfo, context: JobContext) -> BaseState | None:
    try:
        job = JOBS.get(rule.job).build(ship, rule.params, context)
    except Exception:  # noqa: BLE001 - a bad rule or factory must not stop the dispatcher
        log.exception("dispatcher: job %s failed to build for %s", rule.job, ship.symbol)
        return None
    if job is None:
        return None
    if ship_lease(ship.symbol) not in job.tree_claims():
        log.error("dispatcher: job %s for %s does not claim the ship; not started", rule.job, ship.symbol)
        return None
    try:
        actor_for(job)
    except LookupError:
        log.error("dispatcher: job %s built a state of kind %s, which has no actor", rule.job, job.kind)
        return None
    return job


def _park(s: DispatcherState, now: datetime) -> None:
    """Wait for a nudge, a rescan, the end of a ship's backoff, or a retry after a failed scan, whichever is first."""
    deadlines = [t for t in s.retry_after.values() if t > now]
    if s.policy.rescan_seconds is not None:
        deadlines.append(now + timedelta(seconds=s.policy.rescan_seconds))
    if s.scan_error is not None:
        deadlines.append(now + SCAN_RETRY)
    s.busy_until = min(deadlines, default=None)
    s.awaiting_nudge = True


# --- the control object ------------------------------------------------------------------------------------------

class Dispatcher(SupervisorControl):
    """
    The long-running dispatcher a front end holds and calls (`DispatcherControl`):

        async with Supervisor(StepContext(api, clock), store) as supervisor:
            dispatcher = Dispatcher(supervisor)
            await dispatcher.start()          # resumes every stored actor, then finds or starts the dispatcher actor
            ...                               # hand `dispatcher` to the front end
            await dispatcher.execute(parse_command(json))

    `policy` is used only when no dispatcher actor is stored yet; afterwards the stored policy wins (SetPolicy).
    """

    def __init__(self, supervisor: Supervisor, policy: DispatcherPolicy | None = None,
                 jobs: JobRegistry = JOBS):
        super().__init__(supervisor)
        self._initial_policy = policy or DispatcherPolicy()
        self._jobs = jobs
        self.actor_id: str | None = None

    async def start(self) -> str:
        """Resume the stored actors and start (or find) the dispatcher actor. Returns its actor_id."""
        supervisor = self._supervisor
        supervisor.resume_all()
        stored = [s for s in supervisor.store.load(Status.RUNNING) if isinstance(s, DispatcherState)]
        if stored:
            self.actor_id = stored[-1].actor_id  # the most recently saved, if there are several (there should not)
            for extra in stored[:-1]:
                log.warning("cancelling extra dispatcher actor %s", extra.actor_id)
                await supervisor.cancel(extra.actor_id)
        else:
            self._initial_policy.check_jobs(self._jobs)
            state = DispatcherState(policy=self._initial_policy)
            supervisor.add(state)
            self.actor_id = state.actor_id
        supervisor.add_finish_listener(self._on_finish)
        return self.actor_id

    def _on_finish(self, state: BaseState) -> None:
        if state.actor_id != self.actor_id and state.tree_claims():  # it held a ship, which may now be idle
            self._supervisor.nudge(self.actor_id)

    def rescan(self) -> None:
        """Scan the ships now (e.g. after buying one), instead of at the next event or rescan time."""
        self._supervisor.nudge(self.actor_id)

    # --- DispatcherControl ---

    async def execute(self, command) -> CommandResult:
        if self.actor_id is None:
            return CommandResult(ok=False, error="the dispatcher has not been started",
                                 error_kind=ErrorKind.UNAVAILABLE)
        if isinstance(command, SetPolicy):
            return await self._set_policy(command)
        if getattr(command, "actor_id", None) == self.actor_id and command.type == "cancel":
            return CommandResult(ok=False, actor_id=self.actor_id,
                                 error="the dispatcher cannot be cancelled; pause it or disable its policy",
                                 error_kind=ErrorKind.CONFLICT)
        return await super().execute(command)

    def _check_start(self, command: StartActor, state: BaseState) -> None:
        super()._check_start(command, state)
        if isinstance(state, DispatcherState):
            raise Conflict("the dispatcher is already running")

    async def _set_policy(self, command: SetPolicy) -> CommandResult:
        try:
            policy = DispatcherPolicy.model_validate(command.policy)
            policy.check_jobs(self._jobs)
        except (ValidationError, ValueError) as error:
            return CommandResult(ok=False, actor_id=self.actor_id, error=f"{type(error).__name__}: {error}",
                                 error_kind=ErrorKind.INVALID)

        def apply(state: BaseState) -> None:
            if isinstance(state, DispatcherState) and not state.finished:
                state.policy = policy
                state.held = []  # a new policy restates intent: cancelled ships may be assigned again

        state = await self._supervisor.update(self.actor_id, apply)
        self._supervisor.nudge(self.actor_id)
        return CommandResult(ok=True, actor_id=self.actor_id, actor_ids=[self.actor_id],
                             state=state.model_dump(mode="json"))

    def policy(self) -> dict[str, Any]:
        return self._dispatcher_state().policy.model_dump(mode="json")

    def ships(self) -> list[dict[str, Any]]:
        """Every ship as of the last scan, with who holds it and what the dispatcher knows about it."""
        state = self._dispatcher_state()
        holders = self._supervisor.leases.snapshot()
        out = []
        for symbol, ship in sorted(state.ships.items()):
            assignment = state.assignments.get(symbol)
            out.append({**ship.model_dump(mode="json"),
                        "held_by": holders.get(ship_lease(symbol), []),
                        "assignment": assignment.model_dump(mode="json") if assignment else None,
                        "reserved": symbol in state.policy.reserved,
                        "held": symbol in state.held,
                        "job_failures": state.job_failures.get(symbol, 0),
                        "retry_after": state.retry_after[symbol].isoformat() if symbol in state.retry_after
                        else None,
                        "last_outcome": state.last_outcome.get(symbol)})
        return out

    def jobs(self) -> list[dict[str, str]]:
        return self._jobs.describe()

    def _dispatcher_state(self) -> DispatcherState:
        state = self._supervisor.get(self.actor_id) if self.actor_id else None
        if not isinstance(state, DispatcherState):
            raise RuntimeError("the dispatcher has not been started")
        return state
