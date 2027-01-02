"""The grouped ledger: credits summed per actor kind, kind, good, ship, actor, waypoint and hour, grouped in SQL."""
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import Engine, case, func, select
from sqlalchemy.orm import Session

from runtime.cache_tables import LedgerRow

GROUP_KEYS = ("actor_kind", "kind", "good", "ship", "actor_id", "operation_id", "waypoint", "hour")


class LedgerGroup(BaseModel):
    """One group's sums. `keys` holds a value per requested key (None: unknown); `spending` is positive."""
    keys: dict[str, str | None]
    count: int
    units: int
    income: int
    spending: int
    net: int
    first_at: datetime | None = None  # the earliest movement of the group
    last_at: datetime | None = None


class LedgerGroups(BaseModel):
    group: list[str]
    since: datetime | None
    until: datetime | None
    rows: list[LedgerGroup]  # highest net first
    total: LedgerGroup


def hour_bucket(value: datetime | str) -> str:
    """The start of the UTC hour of `value` (a datetime or a stored 'YYYY-MM-DD HH:MM:SS' text), as ISO 8601."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return value.replace(minute=0, second=0, microsecond=0).isoformat().replace("+00:00", "Z")


def _column(key: str, dialect: str) -> Any:
    if key != "hour":
        return getattr(LedgerRow, key)
    if dialect == "sqlite":
        return func.strftime("%Y-%m-%dT%H:00:00Z", LedgerRow.at)
    return func.date_trunc("hour", LedgerRow.at)


def _sums() -> list[Any]:
    income = func.coalesce(func.sum(case((LedgerRow.amount > 0, LedgerRow.amount), else_=0)), 0)
    spending = func.coalesce(func.sum(case((LedgerRow.amount < 0, -LedgerRow.amount), else_=0)), 0)
    return [func.count(LedgerRow.id), func.coalesce(func.sum(LedgerRow.units), 0), income, spending,
            func.min(LedgerRow.at), func.max(LedgerRow.at)]


def _group(keys: dict[str, str | None], sums: Any) -> LedgerGroup:
    *totals, first_at, last_at = sums
    count, units, income, spending = (int(v or 0) for v in totals)
    return LedgerGroup(keys=keys, count=count, units=units, income=income, spending=spending, net=income - spending,
                       first_at=first_at, last_at=last_at)


def grouped_ledger(engine: Engine, group: list[str], since: datetime | None = None, until: datetime | None = None,
                   where: list[Any] | None = None) -> LedgerGroups:
    """Ledger movements in [since, until) that meet the `where` conditions, summed per distinct combination of the
    `group` keys (GROUP_KEYS)."""
    columns = [_column(key, engine.dialect.name) for key in group]
    window = [c for c in (since is not None and LedgerRow.at >= since, until is not None and LedgerRow.at < until)
              if c is not False] + list(where or [])
    query = select(*columns, *_sums()).where(*window).group_by(*columns)
    with Session(engine) as session:
        rows = [_group({k: _text(k, v) for k, v in zip(group, row[:len(group)], strict=True)}, row[len(group):])
                for row in session.execute(query)]
        total = _group({}, session.execute(select(*_sums()).where(*window)).one())
    rows.sort(key=lambda r: -r.net)
    return LedgerGroups(group=group, since=since, until=until, rows=rows, total=total)


def _text(key: str, value: Any) -> str | None:
    return hour_bucket(value) if key == "hour" and value is not None else value
