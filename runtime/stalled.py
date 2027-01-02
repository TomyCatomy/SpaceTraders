"""
Stalled actors (pure): running, unpaused top-level actors that have run steps without progress for a while.

An actor is stalled when it has run at least one step since its last progress (`idle_steps`, runtime/state/
progress.py) and neither it nor any actor it spawned (still running) has made progress for `minimum`. So a long wait
(a flight, a parked actor, a parent whose children get on) is not stalled; a loop that re-arms `busy_until` or
cycles through the same few states is. Of a stalled family only the topmost stalled actor is listed, with the
stalled ones below it in `stalled_children`. An actor that waits by design (`BaseState.parked()`: a `stay`, a station
awaiting its handover, a probe between refreshes) is never stalled; `parked_actors` lists those instead.
Spawned actors run as top-level actors too, with a `parent_id`.
"""
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from runtime.leases import SHIP_PREFIX
from runtime.state import BaseState


def parked_note(state: BaseState) -> str | None:
    """What the actor waits for by design (`BaseState.parked`, any node of its active path), or None."""
    return next((note for node in state.active_path() if (note := node.parked())), None)


def parked_actors(states: list[BaseState]) -> list[dict[str, Any]]:
    """The running, unpaused actors that wait by design, longest parked first: where they are, not a problem."""
    out = [_entry(s, s.progress_at or datetime.min.replace(tzinfo=UTC), [], note) for s in states
           if not s.finished and not s.paused and (note := parked_note(s))]
    return sorted(out, key=lambda e: e["since"])


def stalled_actors(states: list[BaseState], now: datetime, minimum: timedelta) -> list[dict[str, Any]]:
    """The stalled actors among `states` (the running top-level actors), oldest progress first."""
    family = _Family(states)
    stalled = {s.actor_id for s in states if _idle(s) and now - family.since(s) >= minimum}
    top = [s for s in states if s.actor_id in stalled and s.parent_id not in stalled]
    entries = [_entry(s, family.since(s), family.stalled_below(s, stalled)) for s in top]
    return sorted(entries, key=lambda e: e["since"])


def _idle(state: BaseState) -> bool:
    return (not state.finished and not state.paused and state.progress_at is not None and state.idle_steps > 0
            and parked_note(state) is None)


class _Family:
    """The running actors by parent, and each one's latest progress over itself and its descendants."""

    def __init__(self, states: list[BaseState]):
        self._children: dict[str, list[BaseState]] = defaultdict(list)
        for state in states:
            if state.parent_id is not None:
                self._children[state.parent_id].append(state)
        self._since: dict[str, datetime] = {}

    def since(self, state: BaseState) -> datetime:
        if state.actor_id not in self._since:
            own = [state.progress_at] if state.progress_at is not None else []
            below = [self.since(child) for child in self._children[state.actor_id]]
            self._since[state.actor_id] = max(own + below, default=datetime.min.replace(tzinfo=UTC))
        return self._since[state.actor_id]

    def stalled_below(self, state: BaseState, stalled: set[str]) -> list[str]:
        out = []
        for child in self._children[state.actor_id]:
            out += ([child.actor_id] if child.actor_id in stalled else []) + self.stalled_below(child, stalled)
        return out


def _entry(state: BaseState, since: datetime, below: list[str], parked: str | None = None) -> dict[str, Any]:
    path = state.active_path()
    ships = sorted(c.removeprefix(SHIP_PREFIX) for c in state.tree_claims() if c.startswith(SHIP_PREFIX))
    return {"actor_id": state.actor_id, "kind": state.kind, "parent_id": state.parent_id, "ships": ships,
            "phase": " > ".join(f"{node.kind}:{node.phase}" for node in path), "since": since.isoformat(),
            "idle_steps": state.idle_steps, "reason": parked or reason(path), "stalled_children": below}


def reason(path: list[BaseState]) -> str:
    """What the nodes say (`progress_note`), then what the deepest one waits for or failed with."""
    leaf = path[-1]
    parts = [note for node in path if (note := node.progress_note())]
    if leaf.waiting_for:
        parts.append(f"waiting for {leaf.waiting_for}")
    if leaf.busy_until is not None:
        parts.append(f"next step at {leaf.busy_until.isoformat()}")
    if leaf.last_error:
        parts.append(f"{leaf.failures + leaf.outages} failure(s), last: {leaf.last_error}")
    return "; ".join(parts) or f"repeating {leaf.kind}:{leaf.phase}"
