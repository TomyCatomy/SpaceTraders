"""
Progress of a top-level actor, for spotting stalled ones (`GET /actors/stalled`).

After every committed step the runner takes the tree's progress marker (`BaseState.progress_marker()`: a hash of
every node's fields except the ones that change without anything getting done: timers, errors, ids of sub-actors,
fetch results, and the class's own `progress_ignores`). A marker not among the last `RECENT_MARKERS` is progress:
`progress_at` is stamped and `idle_steps` reset. Otherwise `idle_steps` counts the steps run since without progress
(failed ones too), so a round that cycles through a few phases (plan, read, wait, plan again) and re-arms
`busy_until` is no progress, while a long flight (one step, then a wait) runs no idle step at all.
"""
import hashlib
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from runtime.state.base import BaseState

RECENT_MARKERS = 8  # a cycle of up to this many distinct states is still no progress

# BaseState fields that change while nothing gets done.
VOLATILE = frozenset({
    "actor_id", "busy_until", "awaiting_nudge", "paused", "failures", "last_error", "error_code", "failed_permanently",
    "waiting_for", "sub", "spawned", "progress_at", "progress_seen", "idle_steps",
})


def node_marker(node: "BaseState") -> str:
    """One node's fields that count as progress, as JSON, then its sub-actor's. Written by pydantic's own serialiser
    (this runs after every step): fields come in declaration order, dict entries in insertion order."""
    fields = node.model_dump_json(exclude=set(VOLATILE | node.progress_ignores))
    return f"{fields}[{node_marker(node.sub)}]" if node.sub is not None else fields


def tree_marker(state: "BaseState") -> str:
    return hashlib.sha1(node_marker(state).encode()).hexdigest()[:16]


def start_progress(state: "BaseState", now: datetime) -> None:
    """A top-level actor that has never been stamped (new, or stored before progress was tracked) starts now."""
    if state.progress_at is None:
        state.progress_at, state.idle_steps = now, 0
        state.progress_seen = [state.progress_marker()]


def note_step(state: "BaseState", now: datetime) -> None:
    """A step of this top-level actor committed: progress if its marker is new."""
    marker = state.progress_marker()
    if state.progress_at is not None and marker in state.progress_seen:
        state.idle_steps += 1
        return
    state.progress_at, state.idle_steps = now, 0
    state.progress_seen = (state.progress_seen + [marker])[-RECENT_MARKERS:]
