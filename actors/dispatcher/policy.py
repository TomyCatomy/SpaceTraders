"""The dispatcher's policy (rules: which job for which ships) and its state."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, SerializeAsAny, field_validator, model_validator

from actors.automation import Rule, Target
from actors.jobs import JobRegistry, ShipInfo
from actors.operations.pending import PendingStart
from actors.operations.record import Operation
from runtime.state import BaseState, Handed, Then, state_from_dict

SCAN_RETRY = timedelta(seconds=60)  # after a failed scan


MAX_JOB_BACKOFF = timedelta(hours=1)


def job_backoff(failures: int) -> timedelta:
    """How long a ship waits for a new job after `failures` consecutive failed ones: 1 min, 2, 4, ... 1 h."""
    return min(MAX_JOB_BACKOFF, timedelta(minutes=2 ** (failures - 1)))


class DispatcherPolicy(BaseModel):
    """What the dispatcher does; set with the SetPolicy command (the whole policy each time)."""
    enabled: bool = True  # False: start no jobs (running ones go on)
    rules: list[Rule] = []  # tried in order for each idle ship (automation rules; the old JobRule form migrates)
    reserved: list[str] = []  # ships the dispatcher never assigns (left for manual commands)
    rescan_seconds: float | None = Field(default=600, gt=0)  # also rescan this often; None: only on events

    @model_validator(mode="after")
    def _ids(self) -> Self:
        """Rules without an id get `r<position>` (stable for the same list, so a policy compares equal to itself);
        ids must be unique."""
        for number, rule in enumerate(self.rules, 1):
            rule.id = rule.id or f"r{number}"
        ids = [rule.id for rule in self.rules]
        if len(set(ids)) != len(ids):
            raise ValueError(f"rule ids must be unique: {sorted({i for i in ids if ids.count(i) > 1})}")
        return self

    def holds(self, ship: ShipInfo | None) -> bool:
        """The first enabled rule that matches the ship is a `hold` rule (automation leaves it alone)."""
        return ship is not None and next((r.do.hold is not None for r in self.rules if r.enabled and r.matches(ship)),
                                         False)

    def check_jobs(self, registry: JobRegistry) -> None:
        unknown = sorted({kind for rule in self.rules for kind in rule.kinds() if kind not in registry})
        if unknown:
            raise ValueError(f"unknown job kind(s) {unknown}")


class JoinChoice(BaseModel):
    """PLAN's choice to add an idle ship to a running operation (a rule's `join`, or a target's shortfall); START does
    it. `rule` names the rule that chose it (None: a target)."""
    ship: str
    operation: str
    role: str | None = None
    rule: str | None = None


class Assignment(BaseModel):
    actor_id: str
    job: str
    started_at: datetime


class Loan(BaseModel):
    """A ship lent out of a pool to an actor that asked for it (lending.py); given back when the borrower ends."""
    pool: str
    borrower: str


class Handover(BaseModel):
    """A bought ship on its way from its buyer to its receiver (handover.py); the dispatcher holds it meanwhile."""
    buyer: str
    ship: str
    info: ShipInfo
    then: Then
    handed: Handed  # the receiver chosen (`to="held"` with the reason when it cannot take the ship)
    job: SerializeAsAny[BaseState] | None = None  # the job built for it (`to="job"`), started once the buyer let go

    @field_validator("job", mode="before")
    @classmethod
    def _load_job(cls, value: Any) -> Any:
        return state_from_dict(value) if isinstance(value, dict) else value


class Replacement(BaseModel):
    """`assign_job` with `replace` (replace.py): cancel `cancel` (the actor that held the ship), then start the job,
    built once the cancel is through (`job_state`); the dispatcher holds the ship meanwhile."""
    cancel: str
    job: str
    params: dict[str, Any] = {}
    job_state: SerializeAsAny[BaseState] | None = None

    @field_validator("job_state", mode="before")
    @classmethod
    def _load_job(cls, value: Any) -> Any:
        return state_from_dict(value) if isinstance(value, dict) else value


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
    # Ships kept for manual commands, not assigned until released (release_ships, assign_job) or the next SetPolicy:
    # their dispatcher job was cancelled, they were taken out of a pool by a command, or held with hold_ships.
    held: list[str] = []
    loans: dict[str, Loan] = {}  # ship -> where it was lent from and to (kept across policies)
    handovers: dict[str, Handover] = {}  # ship -> a bought ship being handed to its receiver (held until it is)
    replacements: dict[str, Replacement] = {}  # ship -> a job replacing the actor that held it (held until started)
    last_outcome: dict[str, str] = {}  # ship -> "<job> <status>: <error>" of its last finished dispatcher job
    operations: dict[str, Operation] = {}  # actor id -> its record (actors/operations); running and finished
    operations_cursor: datetime | None = None  # finished actors saved before this are recorded (see assign.py)
    starts: dict[str, PendingStart] = {}  # operation id -> an operation waiting for its first bought ship (no actor)
    operation_orders: dict[str, list[str]] = {}  # operation id -> the ship orders buying ships for it

    targets: dict[str, Target] = {}  # operation id -> its target ship count (automation, actors/automation/targets.py)

    pending: SerializeAsAny[BaseState] | None = None  # the job chosen by PLAN, started by START
    pending_ship: str | None = None
    pending_job: str | None = None
    pending_rule: str | None = None  # the rule that chose the job (its id goes into the operation's origin)
    pending_join: JoinChoice | None = None  # or a ship to add to a running operation
    pending_target: str | None = None  # or: `pending` is a purchase (BuyShips) filling this operation's target

    @field_validator("pending", mode="before")
    @classmethod
    def _load_pending(cls, value: Any) -> Any:
        return state_from_dict(value) if isinstance(value, dict) else value
