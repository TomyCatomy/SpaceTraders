"""CacheReader's ledger layer: credit movements, and earnings summed per ship, per actor and per kind."""
from collections.abc import Callable
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from runtime.cache.ledger_groups import LedgerGroups, grouped_ledger
from runtime.cache.reader_surveys import _SurveyReader
from runtime.cache_tables import LedgerRow


class LedgerEntry(BaseModel):
    at: datetime
    kind: str  # PURCHASE, SELL, SHIP_PURCHASE, CONTRACT, JUMP
    amount: int  # + earned, - spent
    ship: str | None
    good: str | None  # trade good, ship type or contract id
    units: int
    waypoint: str | None
    actor_id: str | None  # the top-level actor (job or pool) that held the ship
    actor_kind: str | None
    operation_id: str | None = None  # the operation it was made for (None: before this was recorded)


class Bucket(BaseModel):
    """Credits earned and spent by one ship, actor or kind of movement."""
    key: str | None
    kind: str | None = None  # for actor buckets: the actor's kind
    earned: int = 0
    spent: int = 0  # as a positive number
    net: int = 0
    entries: int = 0

    def add(self, amount: int) -> None:
        self.earned += max(amount, 0)
        self.spent += max(-amount, 0)
        self.net += amount
        self.entries += 1


class Earnings(BaseModel):
    since: datetime | None
    total: Bucket
    by_ship: list[Bucket]  # highest net first; key None: no ship (contract payments)
    by_actor: list[Bucket]  # the job or pool the ship worked for; key None: unknown
    by_kind: list[Bucket]


class _LedgerReader(_SurveyReader):
    def ledger(self, since: datetime | None = None, limit: int | None = 200) -> list[LedgerEntry]:
        """Credit movements since `since`, newest first."""
        query = select(LedgerRow).order_by(LedgerRow.at.desc(), LedgerRow.id.desc()).limit(limit)
        if since is not None:
            query = query.where(LedgerRow.at >= since)
        with Session(self.engine) as session:
            return [LedgerEntry.model_validate(row, from_attributes=True) for row in session.scalars(query)]

    def ledger_groups(self, group: list[str], since: datetime | None = None,
                      until: datetime | None = None) -> LedgerGroups:
        """The ledger summed per combination of `group` keys (runtime/cache/ledger_groups.py), grouped in SQL."""
        return grouped_ledger(self.engine, group, since, until)

    def earnings(self, since: datetime | None = None) -> Earnings:
        """What was earned and spent since `since` (all time without it), in total and by ship, actor and kind."""
        entries = self.ledger(since, limit=None)
        total = Bucket(key=None)
        for entry in entries:
            total.add(entry.amount)
        return Earnings(since=since, total=total, by_ship=_grouped(entries, lambda e: (e.ship, None)),
                        by_actor=_grouped(entries, lambda e: (e.actor_id, e.actor_kind)),
                        by_kind=_grouped(entries, lambda e: (e.kind, None)))


def _grouped(entries: list[LedgerEntry], key: Callable[[LedgerEntry], tuple[str | None, str | None]]) -> list[Bucket]:
    """One bucket per key (with its kind), highest net first."""
    buckets: dict[str | None, Bucket] = {}
    for entry in entries:
        name, kind = key(entry)
        buckets.setdefault(name, Bucket(key=name, kind=kind)).add(entry.amount)
    return sorted(buckets.values(), key=lambda b: -b.net)
