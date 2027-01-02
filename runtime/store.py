"""
Actor state persistence (SQLAlchemy). One row per top-level actor; sub-actors are saved inside their parent's row.

Saves are synchronous: each is a single small upsert (well under a millisecond with SQLite in WAL mode) and happens
at most once per actor step, which the API rate limit keeps to a few per second.

Tables live in the `runtime` schema (runtime/db.py): `actors`, and `leases`, which mirrors what each unfinished
top-level actor's tree claims. Lease rows are written in the same transaction as the actor's state, so after a crash
they always agree with the stored states. The in-memory `LeaseTable` (runtime/leases.py) stays the fast checker; the
table is there to be queried and joined (e.g. with the cache's ships: `lease_holders_with_ships()`).
"""
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import DateTime, String, Text, bindparam, delete, insert, literal, select, update
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Mapped, Session, mapped_column

from runtime import db
from runtime.cache_tables import ShipRow
from runtime.leases import SHIP_PREFIX
from runtime.state import BaseState, Status, state_from_json


class ActorRow(db.RuntimeBase):
    __tablename__ = "actors"

    actor_id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, index=True)
    status: Mapped[str] = mapped_column(String, index=True)
    parent_id: Mapped[str | None] = mapped_column(String, index=True, nullable=True)
    state: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LeaseRow(db.RuntimeBase):
    """A resource (e.g. `ship:SHIP-1`) held by an unfinished top-level actor. Lineage comes from `actors.parent_id`."""
    __tablename__ = "leases"

    resource: Mapped[str] = mapped_column(String, primary_key=True)
    actor_id: Mapped[str] = mapped_column(String, primary_key=True, index=True)


@dataclass
class LeasedShip:
    """A row of `lease_holders_with_ships()`."""
    ship: str
    actor_id: str
    actor_kind: str
    cached: ShipRow | None  # the cache's copy of the ship, if it has one


class StateStore:
    def __init__(self, engine: Engine):
        """`engine` must come from runtime/db.py (`sqlite_engine()`, `memory_engine()`), which maps the schemas."""
        self.engine = engine  # shared with the cache: open sessions on it to use the cache schema
        db.create_all(engine)

    @classmethod
    def sqlite(cls, path: str | Path = "state.db") -> "StateStore":
        """`path` holds the runtime schema; the cache schema is in `state.cache.db` next to it (db.cache_path)."""
        return cls(db.sqlite_engine(path))

    @classmethod
    def in_memory(cls) -> "StateStore":
        """A private in-memory database (both schemas), for tests."""
        return cls(db.memory_engine())

    def save(self, state: BaseState) -> None:
        self.save_many([state])

    def save_many(self, states: list[BaseState]) -> None:
        """Save several top-level actors in one transaction: all of them or none (used when spawning)."""
        # Core statements on one connection rather than ORM `Session.merge` (a SELECT, then a unit-of-work flush):
        # this runs after every actor step, and the ORM path was most of a step's cost.
        now = datetime.now(UTC)
        with self.engine.begin() as connection:
            for state in states:
                _save_row(connection, state, now)
                _save_leases(connection, state)

    def leases(self) -> dict[str, list[str]]:
        """resource -> actors holding it, as stored (same shape as `LeaseTable.snapshot()`)."""
        out: dict[str, list[str]] = {}
        with Session(self.engine) as session:
            for row in session.scalars(select(LeaseRow).order_by(LeaseRow.resource, LeaseRow.actor_id)):
                out.setdefault(row.resource, []).append(row.actor_id)
        return out

    def lease_holders_with_ships(self) -> list[LeasedShip]:
        """
        Every leased ship with the actor holding it and the cache's copy of the ship (None if not cached): the
        example join from the runtime schema to the cache schema. Lease rows hold only the resource key and the
        actor id; everything about the ship comes from the cache.
        """
        query = (select(LeaseRow.resource, LeaseRow.actor_id, ActorRow.kind, ShipRow)
                 .join(ActorRow, ActorRow.actor_id == LeaseRow.actor_id)
                 .outerjoin(ShipRow, LeaseRow.resource == literal(SHIP_PREFIX) + ShipRow.symbol)
                 .where(LeaseRow.resource.startswith(SHIP_PREFIX))
                 .order_by(LeaseRow.resource, LeaseRow.actor_id))
        with Session(self.engine, expire_on_commit=False) as session:
            return [LeasedShip(resource.removeprefix(SHIP_PREFIX), actor_id, kind, ship)
                    for resource, actor_id, kind, ship in session.execute(query)]

    def children_of(self, parent_id: str) -> list[str]:
        with Session(self.engine) as session:
            return list(session.scalars(select(ActorRow.actor_id).where(ActorRow.parent_id == parent_id)))

    def get(self, actor_id: str) -> BaseState | None:
        with Session(self.engine) as session:
            row = session.get(ActorRow, actor_id)
            return None if row is None else state_from_json(row.state)

    def load(self, status: Status | None = None, kind: str | None = None) -> list[BaseState]:
        query = select(ActorRow.state).order_by(ActorRow.updated_at)
        if status is not None:
            query = query.where(ActorRow.status == status.value)
        if kind is not None:
            query = query.where(ActorRow.kind == kind)
        with Session(self.engine) as session:
            return [state_from_json(raw) for raw in session.scalars(query)]

    def delete(self, actor_id: str) -> None:
        with Session(self.engine) as session, session.begin():
            row = session.get(ActorRow, actor_id)
            if row is not None:
                session.delete(row)
            session.execute(delete(LeaseRow).where(LeaseRow.actor_id == actor_id))


# Built once: constructing a statement (and SQLAlchemy's cache key for it) on every step cost more than running it.
_ACTORS, _LEASES = ActorRow.__table__, LeaseRow.__table__
_UPDATE_ACTOR = update(_ACTORS).where(_ACTORS.c.actor_id == bindparam("row_id"))
_INSERT_ACTOR, _INSERT_LEASES = insert(_ACTORS), insert(_LEASES)
_DELETE_LEASES = delete(_LEASES).where(_LEASES.c.actor_id == bindparam("row_id"))


def _save_row(connection: Connection, state: BaseState, now: datetime) -> None:
    values = dict(kind=state.kind, status=state.status.value, parent_id=state.parent_id,
                  state=state.model_dump_json(exclude={"waiting_for"}), updated_at=now)
    updated = connection.execute(_UPDATE_ACTOR, dict(row_id=state.actor_id, **values))
    if updated.rowcount == 0:
        connection.execute(_INSERT_ACTOR, dict(actor_id=state.actor_id, **values))


def _save_leases(connection: Connection, state: BaseState) -> None:
    """The leases a stored state implies: its tree's claims while it runs, nothing once it has finished."""
    connection.execute(_DELETE_LEASES, {"row_id": state.actor_id})
    claims = [] if state.finished else sorted(state.tree_claims())
    if claims:
        connection.execute(_INSERT_LEASES, [dict(resource=r, actor_id=state.actor_id) for r in claims])
