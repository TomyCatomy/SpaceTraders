"""Reading the opportunity log: rows with their actual (so far, for open ones) and the summary per kind."""
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from runtime.cache_tables import OutcomeRow
from runtime.outcomes.store import expected_over, ledger_net, purchase_actual


class OutcomeView(BaseModel):
    key: str
    kind: str
    operation_id: str
    ship: str | None
    status: str  # open, done, failed, stopped
    started_at: datetime
    finished_at: datetime | None
    duration_seconds: float | None  # open: so far (to `until`)
    expected: int | None
    expected_per_hour: float | None
    source: str | None
    inputs: str | None  # JSON
    actual: int | None  # open: the ledger's net so far
    error_pct: float | None = None  # (actual - expected) / |expected| * 100; None without a usable expected


class Summary(BaseModel):
    kind: str
    count: int
    open: int
    expected: int  # sum over the rows that have one
    actual: int  # sum over the same rows
    mean_error_pct: float | None  # mean of the finished rows' error


def error_pct(expected: int | None, actual: int | None) -> float | None:
    return None if not expected or actual is None else round((actual - expected) / abs(expected) * 100, 1)


def read_outcomes(engine: Engine, now: datetime, kind: str | None = None, since: datetime | None = None,
                  operation_id: str | None = None, limit: int | None = 200) -> list[OutcomeView]:
    """Newest first. An open row's actual is the ledger's net up to `now`."""
    query = select(OutcomeRow).order_by(OutcomeRow.started_at.desc(), OutcomeRow.id.desc()).limit(limit)
    for column, value in ((OutcomeRow.kind, kind), (OutcomeRow.operation_id, operation_id)):
        query = query if value is None else query.where(column == value)
    query = query if since is None else query.where(OutcomeRow.started_at >= since)
    with Session(engine) as session:
        views = [OutcomeView.model_validate(row, from_attributes=True) for row in session.scalars(query)]
    return [_filled(engine, now, view) for view in views]


def _filled(engine: Engine, now: datetime, view: OutcomeView) -> OutcomeView:
    if view.status == "open":
        view.actual = (purchase_actual(engine, view.ship, view.inputs, view.started_at, None) if view.kind == "purchase"
                       else ledger_net(engine, view.operation_id, view.ship, view.started_at, None))
        view.duration_seconds = (now - view.started_at).total_seconds()
        view.expected = expected_over(view.expected, view.expected_per_hour, view.duration_seconds)
    view.error_pct = error_pct(view.expected, view.actual)
    return view


def summarize(views: list[OutcomeView]) -> list[Summary]:
    """Per kind, biggest first by count; the error is the mean over finished rows with an expected value."""
    out = []
    for kind in sorted({v.kind for v in views}):
        rows = [v for v in views if v.kind == kind]
        have = [v for v in rows if v.expected is not None]
        errors = [v.error_pct for v in rows if v.status != "open" and v.error_pct is not None]
        out.append(Summary(kind=kind, count=len(rows), open=sum(v.status == "open" for v in rows),
                           expected=sum(v.expected or 0 for v in have), actual=sum(v.actual or 0 for v in have),
                           mean_error_pct=round(sum(errors) / len(errors), 1) if errors else None))
    return sorted(out, key=lambda s: -s.count)
