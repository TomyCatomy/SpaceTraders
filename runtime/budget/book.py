"""`Budget`: the one owner of the agent's credits. Spenders ask before they spend (`ask`), spend from what they were
granted (`spent`), and give back the rest (`release`).

Claims live in the `budget_claims` table, so reservations survive a restart and every spender sees the same ones.
`ask` is idempotent per key (asking again tops the reservation up to `want`, never doubles it), so a step replayed
after a crash holds the same credits. A reservation is freed when its spender ends (`release_owner`, called by the
runner), when its owner no longer runs (`sweep`, at the dispatcher's plan and after a restart) and when nobody asked
for LAPSE. The credits are the spender's fresh reading (`credits=`): the budget never calls the API.
"""
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from runtime import db
from runtime.actor.current import current_actor
from runtime.budget import ranking
from runtime.budget.extras import CANCELLED, BudgetExtras
from runtime.budget.kinds import LAPSE, ClaimKind
from runtime.budget.ranking import Claim
from runtime.budget.stored import spec_row
from runtime.budget.table import ClaimRow
from runtime.clock import Clock


@dataclass(frozen=True)
class Grant:
    """What an ask got: `amount` is the claim's whole reservation now; `waiting` says why it is short of `want`."""
    amount: int
    waiting: str | None = None

    @property
    def ok(self) -> bool:
        return self.waiting is None


class Budget(BudgetExtras):
    def __init__(self, engine: Engine, clock: Clock):
        db.create_all(engine)
        self.engine, self.clock = engine, clock
        self._init_extras()

    def ask(self, key: str, kind: ClaimKind, credits: int, need: int, want: int | None = None,
            minimum: int | None = None, score: float | None = None, reason: str = "",
            owner: str | None = None) -> Grant:
        """Register or refresh claim `key` (it still needs `need`) and make its reservation `want` credits (default
        `need`), or as much as the ranking allows; `waiting` is set unless at least `minimum` (default `want`) is
        held. `want` 0 only registers the claim."""
        want = need if want is None else min(want, need)
        minimum = want if minimum is None else min(minimum, want)
        now = self.clock.now()
        if key in self.cancelled:
            return Grant(0, CANCELLED)
        with Session(self.engine) as session, session.begin():
            self._drop_lapsed(session, now)
            row = self._upsert(session, key, kind, need, score, reason, owner or current_actor.get(), now)
            claims = [_claim(r) for r in session.scalars(select(ClaimRow))]
            me = next(c for c in claims if c.key == key)
            can = min(self._available(claims, me, credits), want)
            total = max(me.reserved, can) if can >= minimum else me.reserved  # less than `minimum`: no part-grant
            short = want > 0 and total < minimum
            row.waiting = ranking.waiting_reason(claims, me, credits, want) if short else None
            row.reserved = total
            return Grant(total, row.waiting)

    def room(self, key: str, kind: ClaimKind, credits: int) -> int:
        """What claim `key` (made or not) could hold reserved now: a trade actor's cash to plan with."""
        if key in self.cancelled:
            return 0
        claims = self.claims()
        mine = next((c for c in claims if c.key == key), Claim(key, kind, 0, 0, None, self.clock.now()))
        if self.specs:
            mine = replace(mine, need=max(mine.need, credits))  # room: as much as it could use
        return self._available(claims, mine, credits)

    def spent(self, key: str, amount: int) -> None:
        """`amount` of the reservation was spent: it no longer holds those credits (they left the account), and a
        budget with money of its own has that much less."""
        with Session(self.engine) as session, session.begin():
            row = session.get(ClaimRow, key)
            if row is None:
                return
            row.reserved = max(0, row.reserved - amount)
            row.need = max(0, row.need - amount)
            spec = self._paid_from(key, ClaimKind(row.kind), amount)
            if spec is not None:
                session.merge(spec_row(spec))
        if spec is not None:
            self.specs = {**self.specs, spec.name: spec}

    def release(self, key: str) -> None:
        with Session(self.engine) as session, session.begin():
            session.execute(delete(ClaimRow).where(ClaimRow.key == key))

    def release_owner(self, owner: str) -> int:
        """Drop every claim of top-level actor `owner` (it ended)."""
        with Session(self.engine) as session, session.begin():
            return session.execute(delete(ClaimRow).where(ClaimRow.owner == owner)).rowcount

    def sweep(self, running: set[str]) -> list[str]:
        """Drop the claims whose owner is not among the `running` top-level actors (crash recovery); returns keys."""
        with Session(self.engine) as session, session.begin():
            gone = [r.key for r in session.scalars(select(ClaimRow)) if r.owner is not None and r.owner not in running]
            session.execute(delete(ClaimRow).where(ClaimRow.key.in_(gone)))
            return gone

    def claims(self) -> list[Claim]:
        """The live claims, in rank order."""
        with Session(self.engine) as session:
            cutoff = self.clock.now() - LAPSE
            return ranking.ranked([c for c in map(_claim, session.scalars(select(ClaimRow)))
                                   if c.asked_at is None or c.asked_at >= cutoff])

    def reserved(self) -> int:
        return sum(c.reserved for c in self.claims())

    def _upsert(self, session: Session, key, kind, need, score, reason, owner, now) -> ClaimRow:
        row = session.get(ClaimRow, key)
        if row is None:
            row = ClaimRow(key=key, kind=kind.value, need=need, reserved=0, score=score, reason=reason,
                           owner=owner, created_at=now, asked_at=now)
            session.add(row)
        else:
            row.kind, row.need, row.score, row.asked_at = kind.value, need, score, now
            row.reason = reason or row.reason
        session.flush()
        return row

    def _drop_lapsed(self, session: Session, now: datetime) -> None:
        session.execute(delete(ClaimRow).where(ClaimRow.asked_at < now - LAPSE))


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _claim(row: ClaimRow) -> Claim:
    return Claim(key=row.key, kind=ClaimKind(row.kind), need=row.need, reserved=row.reserved,
                 score=row.score, created_at=_aware(row.created_at), owner=row.owner, reason=row.reason,
                 waiting=row.waiting, asked_at=_aware(row.asked_at))
