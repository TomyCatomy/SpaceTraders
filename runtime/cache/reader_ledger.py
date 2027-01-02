"""CacheReader's ledger layer: credit movements, and earnings summed per ship, per actor and per kind."""
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import select

from runtime.cache.ledger_groups import LedgerGroup, LedgerGroups, grouped_ledger
from runtime.cache.reader_surveys import _SurveyReader
from runtime.cache_tables import LedgerRow


class LedgerEntry(BaseModel):
    at: datetime
    kind: str  # PURCHASE, SELL, SHIP_PURCHASE, CONTRACT, JUMP, SCRAP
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
        query = select(LedgerRow.__table__).order_by(LedgerRow.at.desc(), LedgerRow.id.desc()).limit(limit)
        if since is not None:
            query = query.where(LedgerRow.at >= since)
        with self.engine.connect() as connection:  # plain rows: ORM objects cost as much again
            return [LedgerEntry.model_validate(row, from_attributes=True) for row in connection.execute(query)]

    def ledger_groups(self, group: list[str], since: datetime | None = None,
                      until: datetime | None = None) -> LedgerGroups:
        """The ledger summed per combination of `group` keys (runtime/cache/ledger_groups.py), grouped in SQL."""
        return grouped_ledger(self.engine, group, since, until)

    def earnings(self, since: datetime | None = None) -> Earnings:
        """What was earned and spent since `since` (all time without it), in total and by ship, actor and kind."""
        by_kind = grouped_ledger(self.engine, ["kind"], since)
        return Earnings(since=since, total=_bucket(None, by_kind.total), by_kind=self._buckets(by_kind, "kind"),
                        by_ship=self._buckets(grouped_ledger(self.engine, ["ship"], since), "ship"),
                        by_actor=self._buckets(grouped_ledger(self.engine, ["actor_id", "actor_kind"], since),
                                               "actor_id", "actor_kind"))

    def _buckets(self, groups: LedgerGroups, key: str, kind: str | None = None) -> list[Bucket]:
        """One bucket per group (already highest net first)."""
        return [_bucket(g.keys[key], g, g.keys[kind] if kind else None) for g in groups.rows]


def _bucket(key: str | None, group: LedgerGroup, kind: str | None = None) -> Bucket:
    return Bucket(key=key, kind=kind, earned=group.income, spent=group.spending, net=group.net, entries=group.count)
