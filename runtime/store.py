"""
Actor state persistence (SQLAlchemy). One row per top-level actor; sub-actors are saved inside their parent's row.

Saves are synchronous: each is a single small upsert (well under a millisecond with SQLite in WAL mode) and happens
at most once per actor step, which the API rate limit keeps to a few per second.
"""
from datetime import UTC, datetime

from sqlalchemy import DateTime, String, Text, create_engine, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import StaticPool

from runtime.state import BaseState, Status, state_from_json


class _Base(DeclarativeBase):
    pass


class ActorRow(_Base):
    __tablename__ = "actors"

    actor_id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, index=True)
    status: Mapped[str] = mapped_column(String, index=True)
    parent_id: Mapped[str | None] = mapped_column(String, index=True, nullable=True)
    state: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StateStore:
    def __init__(self, engine: Engine):
        self._engine = engine
        _Base.metadata.create_all(engine)

    @classmethod
    def sqlite(cls, path: str = "state.db") -> "StateStore":
        engine = create_engine(f"sqlite:///{path}")

        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_connection, _record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()

        return cls(engine)

    @classmethod
    def in_memory(cls) -> "StateStore":
        """A private in-memory database, for tests."""
        return cls(create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool))

    def save(self, state: BaseState) -> None:
        self.save_many([state])

    def save_many(self, states: list[BaseState]) -> None:
        """Save several top-level actors in one transaction: all of them or none (used when spawning)."""
        now = datetime.now(UTC)
        with Session(self._engine) as session, session.begin():
            for state in states:
                session.merge(ActorRow(actor_id=state.actor_id, kind=state.kind, status=state.status.value,
                                       parent_id=state.parent_id, state=state.model_dump_json(exclude={"waiting_for"}),
                                       updated_at=now))

    def children_of(self, parent_id: str) -> list[str]:
        with Session(self._engine) as session:
            return list(session.scalars(select(ActorRow.actor_id).where(ActorRow.parent_id == parent_id)))

    def get(self, actor_id: str) -> BaseState | None:
        with Session(self._engine) as session:
            row = session.get(ActorRow, actor_id)
            return None if row is None else state_from_json(row.state)

    def load(self, status: Status | None = None) -> list[BaseState]:
        query = select(ActorRow.state).order_by(ActorRow.updated_at)
        if status is not None:
            query = query.where(ActorRow.status == status.value)
        with Session(self._engine) as session:
            return [state_from_json(raw) for raw in session.scalars(query)]

    def delete(self, actor_id: str) -> None:
        with Session(self._engine) as session, session.begin():
            row = session.get(ActorRow, actor_id)
            if row is not None:
                session.delete(row)
