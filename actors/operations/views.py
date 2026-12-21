"""The operation views: a record, read live from its actor while that runs (pure; JSON-ready dicts)."""
from typing import Any

from actors.operations.describe import members_of, status_of, waiting_note
from actors.operations.record import Operation, OperationStatus
from runtime.stalled import parked_note
from runtime.state import BaseState


def item(record: Operation, state: BaseState | None) -> dict[str, Any]:
    """One list entry. A running operation's status, members and wait come from `state`, else from the record."""
    live = state is not None and not state.finished
    status = status_of(state) if state is not None else record.status
    members = members_of(state) if live else record.members
    return {"id": record.id, "kind": record.kind, "actor_kind": record.actor_kind, "title": record.title,
            "internal": record.internal, "status": status.value,
            "status_since": _iso(record.status_since or record.started_at),
            "waiting_on": _waiting(state) if live and status is OperationStatus.WAITING else None,
            "ships": [m.model_dump(mode="json") for m in members], "started_at": _iso(record.started_at),
            "finished_at": _iso(record.finished_at),
            "outcome": record.outcome.model_dump(mode="json") if record.outcome else None,
            "origin": record.origin.model_dump(mode="json"), "labels": record.labels}


def detail(record: Operation, state: BaseState | None, loans: list[dict[str, str]],
           children: list[dict[str, str]]) -> dict[str, Any]:
    """The entry plus params, history, where the actor stands, its spawned actors and the loans it is part of."""
    live = state is not None and not state.finished
    return {**item(record, state), "params": record.params,
            "history": [h.model_dump(mode="json") for h in record.history],
            "phase": str(state.phase) if live else None,
            "summary": " > ".join(f"{n.kind}:{n.phase}" for n in state.active_path()) if live else None,
            "last_error": state.last_error if state is not None else None, "children": children, "loans": loans,
            **(state.detail_extra() if live and hasattr(state, "detail_extra") else {})}


def _waiting(state: BaseState) -> dict[str, Any]:
    since = state.progress_at
    return {"reason": waiting_note(state), "since": _iso(since), "parked": parked_note(state) is not None}


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None
