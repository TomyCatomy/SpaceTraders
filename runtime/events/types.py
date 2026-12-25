"""The events: their types, the event model, and the filter a subscriber gives."""
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from runtime.state import BaseState


class EventType(StrEnum):
    STARTED = "actor.started"  # added, spawned or resumed from the store (`resumed`); also after a runner restart
    STEP = "actor.step"  # a step (or reconcile, or a failed attempt) was committed: phase, failures, busy_until...
    PAUSED = "actor.paused"
    RESUMED = "actor.resumed"  # un-paused (a restart from the store is STARTED with `resumed`)
    CANCELLED = "actor.cancelled"  # the cancel was applied; `actor.finished` follows when its task ends
    UPDATED = "actor.updated"  # any other control change (e.g. a new dispatcher policy)
    FINISHED = "actor.finished"  # DONE, FAILED or CANCELLED; its leases are released
    JOB_STARTED = "dispatcher.job_started"  # detail: ship, job, job_actor_id, job_kind
    SHIP_BACKOFF = "dispatcher.ship_backoff"  # a dispatcher job failed; detail: ship, job, failures, retry_after
    SHIP_HELD = "dispatcher.ship_held"  # a dispatcher job was cancelled; the ship waits for a new policy
    SHIPS_MOVED = "dispatcher.ships_moved"  # a background move_ships finished; detail: ships, from, to
    ALLOCATION_FAILED = "dispatcher.allocation_failed"  # a background move_ships failed; detail: ships, from, to, error
    SHIP_HANDED = "dispatcher.ship_handed"  # a bought ship reached its receiver; detail: ship, buyer, to, actor_id
    LAGGED = "lagged"  # this subscriber lost `detail.dropped` events: resync


class RuntimeEvent(BaseModel):
    """
    One event, JSON-ready. Actor events describe a top-level actor after the change: `phase` and `status` are the
    top-level node's; `summary` shows the active path of called sub-actors ("trade:BUY > travel:HOP > navigate:
    ORBIT"); `failures`, `busy_until` and `waiting_for` are the active (deepest) node's; `claims` are the resources the
    tree holds (empty once finished). `state` is the whole state, only for subscribers that asked for it.
    """
    seq: int = 0  # set by the bus
    type: EventType
    at: datetime
    actor_id: str | None = None
    kind: str | None = None
    parent_id: str | None = None
    phase: str | None = None
    status: str | None = None
    paused: bool = False
    resumed: bool = False  # STARTED: loaded from the store (or restarted), not new
    waiting_for: str | None = None
    busy_until: datetime | None = None
    failures: int = 0
    last_error: str | None = None
    error_code: int | None = None
    summary: str | None = None
    claims: list[str] = []
    detail: dict[str, Any] = {}
    state: dict[str, Any] | None = None

    @classmethod
    def for_actor(cls, type: EventType, state: BaseState, at: datetime, include_state: bool = False,
                  **fields: Any) -> "RuntimeEvent":
        return cls(type=type, at=at, actor_id=state.actor_id, kind=state.kind, parent_id=state.parent_id,
                   phase=str(state.phase), status=state.status.value, paused=state.paused,
                   claims=[] if state.finished else sorted(state.tree_claims()),
                   state=state.model_dump(mode="json") if include_state else None,
                   **_progress_fields(state), **fields)


def _progress_fields(state: BaseState) -> dict[str, Any]:
    """Where the actor's active chain stands: its leaf's wait and errors, and the chain's summary."""
    path = state.active_path()
    leaf = path[-1]
    return dict(waiting_for="paused" if state.paused and not state.finished else leaf.waiting_for,
                busy_until=leaf.busy_until, failures=leaf.failures + leaf.outages,
                last_error=state.last_error or leaf.last_error,
                error_code=next((n.error_code for n in state.walk() if n.error_code is not None), None),
                summary=" > ".join(f"{n.kind}:{n.phase}" for n in path))


@dataclass(frozen=True)
class EventFilter:
    """Which events a subscriber wants; None: any. `actor_ids` also matches the actors they spawned (`parent_id`).
    `lagged` always passes."""
    kinds: frozenset[str] | None = None
    actor_ids: frozenset[str] | None = None
    types: frozenset[str] | None = None

    def matches(self, event: RuntimeEvent) -> bool:
        if event.type is EventType.LAGGED:
            return True
        return ((self.kinds is None or event.kind in self.kinds)
                and (self.actor_ids is None or event.actor_id in self.actor_ids or event.parent_id in self.actor_ids)
                and (self.types is None or event.type.value in self.types))


ANY = EventFilter()
