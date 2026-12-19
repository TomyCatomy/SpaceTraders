"""Queries over the stored actors that no actor step needs: what finished since a cursor."""
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from runtime.state import BaseState, Status, state_from_json
from runtime.store import ActorRow


def finished_since(engine: Engine, cursor: datetime | None) -> tuple[list[tuple[BaseState, datetime]], datetime | None]:
    """The finished top-level actors saved at or after `cursor` (all when None), oldest first, each with when it was
    saved, and the cursor to ask from next time (the latest save seen, else `cursor`)."""
    query = (select(ActorRow.state, ActorRow.updated_at)
             .where(ActorRow.parent_id.is_(None), ActorRow.status != Status.RUNNING.value)
             .order_by(ActorRow.updated_at))
    if cursor is not None:
        query = query.where(ActorRow.updated_at >= cursor)
    with Session(engine) as session:
        rows = [(state_from_json(raw), at.replace(tzinfo=at.tzinfo or UTC)) for raw, at in session.execute(query)]
    return rows, (rows[-1][1] if rows else cursor)
