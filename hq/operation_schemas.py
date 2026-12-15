"""Response models of the operation routes (`GET /operations*`; design: docs/design/operations.md)."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel


class RoleView(BaseModel):
    min: int
    max: int | None
    live: bool  # can change while running (not before the members protocol, step 3)


class KindView(BaseModel):
    kind: str
    title: str
    description: str
    roles: dict[str, RoleView]
    limits: list[dict[str, str]]  # {"code": ..., "per"?: ...}: enforced from step 6
    run_mode: str  # `copies` (a pool of independent copies, one per ship) or `coordinated`
    internal: bool


class MemberView(BaseModel):
    ship: str
    role: str
    site: str | None
    lent: bool  # on loan to or from another actor


class WaitingOn(BaseModel):
    reason: str | None
    since: datetime | None


class OutcomeView(BaseModel):
    status: str
    reason: str | None


class OriginView(BaseModel):
    by: str  # operator | rule | purchase
    rule_id: str | None


class OperationItem(BaseModel):
    """An operation in a list. The id is the id of its top-level actor (`GET /actors/{id}` is the debug view)."""
    id: str
    kind: str
    actor_kind: str
    title: str
    internal: bool
    status: str  # starting | running | waiting | paused | done | failed | stopped
    status_since: datetime | None
    waiting_on: WaitingOn | None
    ships: list[MemberView]
    started_at: datetime | None  # None: found already running (recorded at HQ's start)
    finished_at: datetime | None
    outcome: OutcomeView | None
    origin: OriginView
    labels: list[str]


class HistoryView(BaseModel):
    at: datetime | None
    event: str  # started | adopted | paused | resumed | finished
    status: str
    note: str | None


class ChildView(BaseModel):
    id: str
    kind: str
    status: str


class LoanView(BaseModel):
    ship: str
    pool: str
    borrower: str


class OperationView(OperationItem):
    params: dict[str, Any]
    history: list[HistoryView]
    phase: str | None  # the top-level actor's phase, while it runs
    summary: str | None  # its active path of called sub-actors
    last_error: str | None
    children: list[ChildView]  # running actors it spawned
    loans: list[LoanView]
