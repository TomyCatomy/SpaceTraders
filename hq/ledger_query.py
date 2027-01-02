"""Filtered reads of the ledger for the HQ routes: by operation, ship, good and kind (SQL on the cache's table)."""
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from runtime.cache import GROUP_KEYS, CacheReader, LedgerEntry, LedgerGroups
from runtime.cache.ledger_groups import grouped_ledger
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
    waypoint: str | None = None
    actor_kind: str | None = None

    def narrows(self) -> bool:
        return any(v is not None for v in (self.operation_id, self.ship, self.good, self.kind, self.waypoint,
                                            self.actor_kind))

    def conditions(self) -> list[Any]:
        """The narrowing conditions (not the window): the operation (rows before `operation_id` was recorded: the
        actor that held the ship), ship, good and kind."""
        found = [column == value for column, value in
                 ((LedgerRow.ship, self.ship), (LedgerRow.good, self.good), (LedgerRow.kind, self.kind),
                  (LedgerRow.waypoint, self.waypoint), (LedgerRow.actor_kind, self.actor_kind))
                 if value is not None]
        if self.operation_id is not None:
            found.append(or_(LedgerRow.operation_id == self.operation_id, and_(
                LedgerRow.operation_id.is_(None), LedgerRow.actor_id == self.operation_id)))
        return found

    def select(self) -> Any:
        query = select(LedgerRow).order_by(LedgerRow.at.desc(), LedgerRow.id.desc()).where(*self.conditions())
        if self.since is not None:
            query = query.where(LedgerRow.at >= self.since)
        if self.until is not None:
            query = query.where(LedgerRow.at < self.until)
        return query


def entries(cache: CacheReader, found: LedgerFilter, limit: int | None, offset: int = 0) -> list[LedgerEntry]:
    """The newest matching movements first (at most `limit`)."""
    with Session(cache.engine) as session:
        rows = session.scalars(found.select().limit(limit).offset(offset or None))
        return [LedgerEntry.model_validate(row, from_attributes=True) for row in rows]


def groups(cache: CacheReader, group: list[str], found: LedgerFilter) -> LedgerGroups:
    """The matching movements summed per `group` keys, highest net first (grouped in SQL, as
    `CacheReader.ledger_groups`)."""
    return grouped_ledger(cache.engine, group, found.since, found.until, found.conditions())


def sold_goods(cache: CacheReader, ships: list[str] | None = None, operation_id: str | None = None) -> dict[str, int]:
    """Units sold per good (ledger kind SELL), by `ships` or by an operation (the actor that held the ships)."""
    found = LedgerFilter(operation_id=operation_id, kind="SELL")
    totals: dict[str, int] = {}
    for entry in entries(cache, found, None):
        if entry.good and (ships is None or entry.ship in ships):
            totals[entry.good] = totals.get(entry.good, 0) + entry.units
    return totals


__all__ = ["GROUP_KEYS", "LedgerFilter", "entries", "groups", "sold_goods"]
