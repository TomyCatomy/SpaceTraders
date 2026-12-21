"""The change that gives back the ships an operation borrowed (`BaseState.release_loans`), paused or running."""
from dataclasses import dataclass, field

from runtime.state import BaseState, Removal
from runtime.supervisor import Supervisor


@dataclass
class ReleaseLoans:
    """One `Supervisor.update` change: checks and removes the borrowed `ships` from the state, then shrinks its lease.
    `removal.finishing` lists the ships still busy with a lot (`finish=False`: refused instead, nothing changed)."""
    supervisor: Supervisor
    ships: list[str]
    finish: bool = True
    removal: Removal = field(default_factory=Removal)

    def __call__(self, state: BaseState) -> None:
        self.removal = state.release_loans(self.ships, finish=self.finish)
        self.supervisor.leases.lease(state.actor_id, state.parent_id, state.tree_claims())  # shrinks: no conflict
