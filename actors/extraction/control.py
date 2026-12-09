"""ExtractionControl: ships into and out of a running Extraction, as MultiShipControl does for pools."""
from collections.abc import Callable, Iterable, Mapping

from actors.extraction.changes import AddRole, MoveExtractors, NotAnExtraction, Remove, running_extraction
from actors.extraction.state import ExtractionState
from actors.jobs import ShipInfo
from actors.multi_ship import AllocationError, ShipLeased, UnknownShip
from runtime.leases import LeaseConflict
from runtime.state import BaseState
from runtime.supervisor import Supervisor


class ExtractionControl:
    """
    Adds ships to a running Extraction by role (extractor, transport, store, surveyor), removes them and moves
    extractors to another site. `fleet` is the fleet as the caller knows it (symbol -> ShipInfo). Every method raises
    an `AllocationError` on an erroneous request and then has changed nothing. Ships added must be free (no actor
    holds them); removed ships finish their cycle first and leave in the extraction's next step after it.
    """

    def __init__(self, supervisor: Supervisor, fleet: Callable[[], Mapping[str, ShipInfo]]):
        self._supervisor = supervisor
        self._fleet = fleet

    async def add_ships(self, actor_id: str, role: str, ships: str | Iterable[str], site: str | None = None,
                        mode: str | None = None) -> list[str]:
        """Give `ships` `role` (at `site`, for every role but transport). Returns the ships."""
        ids = self._known(ships)
        await self._update(actor_id, AddRole(self._lease, role, ids, site, mode))
        return ids

    async def remove_ships(self, actor_id: str, ships: str | Iterable[str]) -> list[str]:
        """Take ships out of every role. Returns those still finishing a cycle (leased until it ends)."""
        change = Remove(_ids(ships))
        await self._update(actor_id, change)
        return change.finishing

    async def move_extractors(self, actor_id: str, ships: str | Iterable[str], waypoint: str,
                              mode: str | None = None) -> list[str]:
        """Extractors go on to the site at `waypoint` (a new site without a store if none) after their cycle."""
        ids = _ids(ships)
        await self._update(actor_id, MoveExtractors(ids, waypoint, mode))
        return ids

    def state(self, actor_id: str) -> ExtractionState:
        state = self._supervisor.get(actor_id)
        if state is None:
            raise NotAnExtraction(f"no actor {actor_id}")
        if not self._supervisor.is_running(actor_id):
            raise NotAnExtraction(f"actor {actor_id} is not running")
        return running_extraction(state)

    def _known(self, ships: str | Iterable[str]) -> list[str]:
        ids, fleet = _ids(ships), self._fleet()
        unknown = [ship for ship in ids if ship not in fleet]
        if unknown:
            raise UnknownShip(f"no such ship(s): {unknown}")
        return ids

    def _lease(self, s: ExtractionState, claims: set[str]) -> None:
        try:
            self._supervisor.leases.lease(s.actor_id, s.parent_id, claims)
        except LeaseConflict as error:
            raise ShipLeased(str(error)) from error

    async def _update(self, actor_id: str, change: Callable[[BaseState], None]) -> None:
        self.state(actor_id)  # only running extractions: an add edits the live lease table
        await self._supervisor.update(actor_id, change)
        self._supervisor.nudge(actor_id)


def _ids(ships: str | Iterable[str]) -> list[str]:
    ids = [ships] if isinstance(ships, str) else list(ships)
    if not ids:
        raise AllocationError("no ships given")
    if len(set(ids)) != len(ids):
        raise AllocationError(f"ships given more than once: {ids}")
    return ids
