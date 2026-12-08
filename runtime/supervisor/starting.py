"""Starting actors: new, spawned and resumed ones."""
from typing import Callable

from runtime.leases import LeaseConflict
from runtime.state import BaseState, Status
from runtime.supervisor.base import log
from runtime.supervisor.tasks import _SupervisorTasks


class _SupervisorStarting(_SupervisorTasks):
    """Starting actors with their leases: new ones, spawned children, and stored ones after a restart."""

    def add(self, state: BaseState) -> None:
        """Start a new top-level actor. Raises LeaseConflict if it claims a ship another actor holds."""
        if state.actor_id in self._tasks:
            raise ValueError(f"actor {state.actor_id} is already running")
        self.leases.lease(state.actor_id, state.parent_id, state.tree_claims())
        self._store.save(state)
        self._start(state, resumed=False)

    def update_claims(self, state: BaseState) -> None:
        """Re-lease what a top-level actor's tree claims now. Raises LeaseConflict and changes nothing on conflict."""
        self.leases.lease(state.actor_id, state.parent_id, state.tree_claims())

    def lease_children(self, children: list[BaseState], parent_id: str) -> None:
        """Lease new children all or nothing (siblings may not share a ship). Call before `spawn()`."""
        self.leases.lease_many([(c.actor_id, parent_id, c.tree_claims()) for c in children])

    def spawn(self, children: list[BaseState], parent: BaseState) -> None:
        """Save `parent` and its new, already leased `children` in one transaction, then start the children."""
        self._store.save_many([parent, *children])
        for child in children:
            self._start(child, resumed=False)

    def resume_all(self) -> int:
        """
        Start every stored actor that has not finished. Returns how many were resumed.

        Leases are rebuilt from the stored states. They cannot conflict unless the database was edited by hand;
        an actor that does conflict is marked FAILED instead of being started.
        """
        states = [s for s in self._store.load(Status.RUNNING) if s.actor_id not in self._tasks]
        states.sort(key=_ancestors_first({s.actor_id: s.parent_id for s in states}))
        return sum(self._resume(state) for state in states)

    def _resume(self, state: BaseState) -> bool:
        try:
            self.leases.lease(state.actor_id, state.parent_id, state.tree_claims())
        except LeaseConflict as error:
            log.error("not resuming actor %s: %s", state.actor_id, error)
            state.status, state.last_error = Status.FAILED, f"LeaseConflict on resume: {error}"
            self._store.save(state)
            return False
        self._start(state, resumed=True)
        return True

    def _ensure_running(self, actor_ids: list[str]) -> None:
        """Start each stored, unfinished actor among `actor_ids` that has no task (e.g. a child of a resumed parent).
        Not while stopping: a child whose task was just cancelled has no task either."""
        if self._stopping:
            return
        for actor_id in actor_ids:
            if actor_id not in self._tasks:
                state = self._stored(actor_id)
                if not state.finished:
                    self.leases.lease(state.actor_id, state.parent_id, state.tree_claims())
                    self._start(state, resumed=True)


def _ancestors_first(parents: dict[str, str | None]) -> Callable[[BaseState], int]:
    """A sort key: an actor's depth among `parents`. A lease lent to a descendant needs its lineage known."""
    def depth(state: BaseState) -> int:
        n, parent = 0, state.parent_id
        while parent in parents and n < len(parents):
            n, parent = n + 1, parents[parent]
        return n
    return depth
