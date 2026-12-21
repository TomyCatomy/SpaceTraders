"""Writing the opportunity log (cache writes; the module-level helpers call a cache that has the methods)."""
import json
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from runtime.cache_tables import LedgerRow, OutcomeRow


def note_outcome(cache: Any, key: str, *, kind: str, operation_id: str, at: datetime, ship: str | None = None,
                 expected: int | None = None, expected_per_hour: float | None = None, source: str | None = None,
                 inputs: dict[str, Any] | None = None) -> None:
    """Log an opportunity at its decision (or refine the estimate of one still open). No-op without a cache that
    takes it."""
    if (write := getattr(cache, "note_outcome", None)) is not None:
        write(key, kind=kind, operation_id=operation_id, at=at, ship=ship, expected=expected,
              expected_per_hour=expected_per_hour, source=source, inputs=inputs)


def close_outcome(cache: Any, key: str, at: datetime, status: str = "done", actual: int | None = None) -> None:
    """Finish an opportunity: its actual (the ledger's, unless given), duration and status."""
    if (write := getattr(cache, "close_outcome", None)) is not None:
        write(key, at, status, actual)


def ledger_net(engine: Engine, operation_id: str | None, ship: str | None, since: datetime,
               until: datetime | None) -> int:
    """The ledger's net credits for an operation (one ship's, if given; any operation's if None) in [since, until]."""
    query = select(func.coalesce(func.sum(LedgerRow.amount), 0)).where(LedgerRow.at >= since)
    if operation_id is not None:
        query = query.where(LedgerRow.operation_id == operation_id)
    if until is not None:
        query = query.where(LedgerRow.at <= until)
    if ship is not None:
        query = query.where(LedgerRow.ship == ship)
    with Session(engine) as session:
        return int(session.scalar(query) or 0)


def purchase_actual(engine: Engine, ship: str, inputs: str | None, since: datetime, until: datetime | None) -> int:
    """A bought ship's P/L so far: what it made under any operation, less its price (in the row's `inputs`)."""
    price = (json.loads(inputs) if inputs else {}).get("price") or 0
    return ledger_net(engine, None, ship, since, until) - price


def upsert(engine: Engine, key: str, fields: dict[str, Any]) -> None:
    fields = {**fields, "inputs": None if fields.get("inputs") is None else json.dumps(fields["inputs"], default=str)}
    with Session(engine) as session, session.begin():
        row = session.scalar(select(OutcomeRow).where(OutcomeRow.key == key))
        if row is None:
            session.add(OutcomeRow(key=key, started_at=fields.pop("at"), **fields))
        elif row.status == "open":  # a refined estimate; where it started and for whom stay
            for name in ("expected", "expected_per_hour", "source", "inputs"):
                if fields[name] is not None:
                    setattr(row, name, fields[name])


def close(engine: Engine, key: str, at: datetime, status: str, actual: int | None) -> None:
    with Session(engine) as session:
        row = session.scalar(select(OutcomeRow).where(OutcomeRow.key == key))
        if row is None or row.status != "open":
            return
        operation_id, ship, started = row.operation_id, row.ship, row.started_at
    actual = ledger_net(engine, operation_id, ship, started, at) if actual is None else actual
    with Session(engine) as session, session.begin():
        row = session.scalar(select(OutcomeRow).where(OutcomeRow.key == key))
        if row is not None and row.status == "open":
            row.status, row.finished_at, row.actual = status, at, actual
            row.duration_seconds = (at - started).total_seconds()
            row.expected = expected_over(row.expected, row.expected_per_hour, row.duration_seconds)


def expected_over(expected: int | None, per_hour: float | None, seconds: float | None) -> int | None:
    """An estimate given per hour only (an extraction) counts for as long as the opportunity ran."""
    return expected if expected is not None or per_hour is None or seconds is None else round(per_hour * seconds / 3600)
