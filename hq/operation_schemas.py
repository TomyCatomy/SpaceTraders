"""Response models of the operation routes (`GET /operations*`; design: docs/design/operations.md)."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel


class RoleView(BaseModel):
    min: int
    max: int | None
    live: bool  # ships can join and leave while it runs (`role_not_live` otherwise)
    prerequisites: dict[str, Any] = {}  # what a ship needs (`ShipPrerequisites`: roles, min_cargo_capacity, ...)


class NeedView(BaseModel):
    what: str
    ok: bool  # met now (from the cache)
    code: str  # the refusal of `POST /operations` while it is not
    fix: dict[str, Any] | None  # a request that would meet it


class KindView(BaseModel):
    kind: str
    title: str
    description: str
    roles: dict[str, RoleView]
    limits: list[dict[str, str]]  # {"code": ..., "per"?: ...}: enforced when an operation starts
    run_mode: str  # `copies` (a pool of independent copies, one per ship) or `coordinated`
    internal: bool
    startable: bool  # `POST /operations` starts it
    params_schema: dict[str, Any] | None  # JSON Schema of `params`; `x-live` marks those `PATCH` may change
    live_params: list[str]
    needs: list[NeedView]  # what it needs from the cache now, each with a `fix`


class MemberView(BaseModel):
    ship: str
    role: str
    site: str | None
    lent: bool  # on loan to or from another actor


class WaitingOn(BaseModel):
    reason: str | None
    since: datetime | None
    parked: bool = False  # waiting by design (a ship kept somewhere, a stand-by): not a problem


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
    target: dict[str, Any] | None = None  # `ships` / `roles` / `buy` wanted, `members`, `shortfall`, `message`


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
    orders: list[dict[str, Any]] = []  # ship orders buying for it: shipyard per type, ships bought and prices paid
