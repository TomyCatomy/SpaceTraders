"""The dispatcher's policy (rules: which job for which ships) and its state."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, SerializeAsAny, field_validator

from actors.jobs import JobRegistry, ShipInfo
from actors.operations.pending import PendingStart
from actors.operations.record import Operation
from runtime.state import BaseState, Handed, Then, state_from_dict

SCAN_RETRY = timedelta(seconds=60)  # after a failed scan


MAX_JOB_BACKOFF = timedelta(hours=1)


def job_backoff(failures: int) -> timedelta:
    """How long a ship waits for a new job after `failures` consecutive failed ones: 1 min, 2, 4, ... 1 h."""
    return min(MAX_JOB_BACKOFF, timedelta(minutes=2 ** (failures - 1)))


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

    pending: SerializeAsAny[BaseState] | None = None  # the job chosen by PLAN, started by START
    pending_ship: str | None = None
    pending_job: str | None = None

    @field_validator("pending", mode="before")
    @classmethod
    def _load_pending(cls, value: Any) -> Any:
        return state_from_dict(value) if isinstance(value, dict) else value
