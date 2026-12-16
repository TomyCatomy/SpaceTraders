"""Filtered reads of the ledger for the HQ routes: by operation, ship, good and kind (SQL on the cache's table)."""
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from runtime.cache import GROUP_KEYS, CacheReader, LedgerEntry, LedgerGroup, LedgerGroups
from runtime.cache.ledger_groups import hour_bucket
from runtime.cache_tables import LedgerRow


@dataclass(frozen=True)
class LedgerFilter:
    """Which movements: `operation_id` (the operation the movement was made for), `ship`, `good`, `kind`, a window."""
    operation_id: str | None = None
    ship: str | None = None
    good: str | None = None
    kind: str | None = None
    since: datetime | None = None
    until: datetime | None = None

    def narrows(self) -> bool:
        return any(v is not None for v in (self.operation_id, self.ship, self.good, self.kind))

    def select(self) -> Any:
        columns = ((LedgerRow.ship, self.ship), (LedgerRow.good, self.good), (LedgerRow.kind, self.kind))
        query = select(LedgerRow).order_by(LedgerRow.at.desc(), LedgerRow.id.desc())
        if self.operation_id is not None:  # rows before `operation_id` was recorded: the actor that held the ship
            query = query.where(or_(LedgerRow.operation_id == self.operation_id, and_(
                LedgerRow.operation_id.is_(None), LedgerRow.actor_id == self.operation_id)))
        for column, value in columns:
            if value is not None:
                query = query.where(column == value)
        if self.since is not None:
            query = query.where(LedgerRow.at >= self.since)
        if self.until is not None:
            query = query.where(LedgerRow.at < self.until)
        return query


def entries(cache: CacheReader, found: LedgerFilter, limit: int | None) -> list[LedgerEntry]:
    """The newest matching movements first (at most `limit`)."""
    with Session(cache.engine) as session:
        rows = session.scalars(found.select().limit(limit))
        return [LedgerEntry.model_validate(row, from_attributes=True) for row in rows]


def groups(cache: CacheReader, group: list[str], found: LedgerFilter) -> LedgerGroups:
    """The matching movements summed per `group` keys, highest net first (as `CacheReader.ledger_groups`)."""
    if not found.narrows():
        return cache.ledger_groups(group, found.since, found.until)
    sums: dict[tuple, list[int]] = {}
    total = [0, 0, 0, 0]
    for entry in entries(cache, found, None):
        key = tuple(hour_bucket(entry.at) if k == "hour" else getattr(entry, k) for k in group)
        _add(sums.setdefault(key, [0, 0, 0, 0]), entry)
        _add(total, entry)
    rows = sorted((_row(dict(zip(group, key, strict=True)), s) for key, s in sums.items()), key=lambda r: -r.net)
    return LedgerGroups(group=group, since=found.since, until=found.until, rows=rows, total=_row({}, total))


def _add(sums: list[int], entry: LedgerEntry) -> None:
    sums[0] += 1
    sums[1] += entry.units
    sums[2] += max(entry.amount, 0)
    sums[3] += max(-entry.amount, 0)


def _row(keys: dict[str, str | None], sums: list[int]) -> LedgerGroup:
    count, units, income, spending = sums
    return LedgerGroup(keys=keys, count=count, units=units, income=income, spending=spending, net=income - spending)


def sold_goods(cache: CacheReader, ships: list[str] | None = None, operation_id: str | None = None) -> dict[str, int]:
    """Units sold per good (ledger kind SELL), by `ships` or by an operation (the actor that held the ships)."""
    found = LedgerFilter(operation_id=operation_id, kind="SELL")
    totals: dict[str, int] = {}
    for entry in entries(cache, found, None):
        if entry.good and (ships is None or entry.ship in ships):
            totals[entry.good] = totals.get(entry.good, 0) + entry.units
    return totals


__all__ = ["GROUP_KEYS", "LedgerFilter", "entries", "groups", "sold_goods"]
