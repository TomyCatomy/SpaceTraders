"""The operation record: what the dispatcher keeps of every top-level actor, so it survives as history."""
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

HISTORY_LIMIT = 20  # lifecycle entries kept per record
KEEP_FINISHED = 200  # finished operations kept in the dispatcher's state (the oldest are dropped)
KEEP_FINISHED_INTERNAL = 20  # ... and of the actors that are no operator kind (a fetch, a travel)


class OperationStatus(StrEnum):
    STARTING = "starting"  # running, no step committed yet
    RUNNING = "running"
    WAITING = "waiting"  # running by design but idle (a parked probe, a trade with no paying route)
    PAUSED = "paused"
    DONE = "done"
    FAILED = "failed"
    STOPPED = "stopped"  # the actor was cancelled


FINISHED = frozenset({OperationStatus.DONE, OperationStatus.FAILED, OperationStatus.STOPPED})


class Member(BaseModel):
    """A ship in an operation with its role (and the site it works at, for kinds with sites)."""
    ship: str
    role: str
    site: str | None = None
    lent: bool = False  # on loan to or from another actor (borrowed buyer, lent pool ship)


class Origin(BaseModel):
    by: Literal["operator", "rule", "purchase"] = "operator"  # operator: a command, `POST /actors` or unknown
    rule_id: str | None = None  # rules have no ids yet (step 7)


class Outcome(BaseModel):
    status: OperationStatus
    reason: str | None = None


class HistoryEntry(BaseModel):
    at: datetime | None  # None: not known (recorded from a stored actor)
    event: Literal["started", "adopted", "paused", "resumed", "finished"]
    status: OperationStatus
    note: str | None = None


class Operation(BaseModel):
    """
    One record; `id` is the actor id of the top-level actor, `kind` the operation kind (kinds.py).

    Immutable: a change makes a new record (`model_copy(update=...)`), and a copy of the dispatcher's state shares the
    records instead of copying them (the dispatcher's steps run on a deep copy of its state, which would cost more
    with every record kept).
    """
    model_config = ConfigDict(frozen=True)

    id: str
    kind: str
    actor_kind: str
    title: str
    internal: bool = False  # not an operator kind: hidden from the list unless asked for
    status: OperationStatus = OperationStatus.RUNNING  # lifecycle as of the last event; live status in the view
    status_since: datetime | None = None
    params: dict[str, Any] = {}
    origin: Origin = Origin()
    labels: list[str] = []
    started_at: datetime | None = None  # None: recorded from a stored actor (its start was not seen)
    finished_at: datetime | None = None
    outcome: Outcome | None = None
    members: list[Member] = []  # as of the last event; a running operation's view reads them live
    history: list[HistoryEntry] = []

    @property
    def finished(self) -> bool:
        return self.status in FINISHED

    def __deepcopy__(self, memo: dict) -> "Operation":
        return self
