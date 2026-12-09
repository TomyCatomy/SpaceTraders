"""ExtractionControl: ships into and out of a running Extraction, as MultiShipControl does for pools."""
from collections.abc import Callable, Iterable, Mapping

from actors.extract import MINE
from actors.extraction.changes import AddRole, NotAnExtraction, Remove, running_extraction
from actors.extraction.moves import MoveExtractors, SetSale
from actors.extraction.sell_here import resolve_sell_at
from actors.extraction.site import AUTO, HERE
from actors.extraction.state import ExtractionState
from actors.jobs import ShipInfo
from actors.multi_ship import AllocationError, ShipLeased, UnknownShip
from runtime.cache import system_of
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
                        mode: str | None = None, sale: str | None = None) -> list[str]:
        """Give `ships` `role` (at `site`, for every role but transport; a new site with `sale` here or auto only
        where a market nearby buys what it yields: NoSaleMarket). Returns the ships."""
        ids = self._known(ships)
        sell_at = self._sell_at(actor_id, site, mode, sale)
        await self._update(actor_id, AddRole(self._lease, role, ids, site, mode, sale, sell_at))
        return ids

    async def remove_ships(self, actor_id: str, ships: str | Iterable[str]) -> list[str]:
        """Take ships out of every role. Returns those still finishing a cycle (leased until it ends)."""
        change = Remove(_ids(ships))
        await self._update(actor_id, change)
        return change.finishing

    async def move_extractors(self, actor_id: str, ships: str | Iterable[str], waypoint: str,
                              mode: str | None = None, sale: str | None = None) -> list[str]:
        """Extractors go on to the site at `waypoint` (a new site without a store if none; `sale` as for
        add_ships) after their cycle."""
        ids = _ids(ships)
        sell_at = self._sell_at(actor_id, waypoint, mode, sale)
        await self._update(actor_id, MoveExtractors(ids, waypoint, mode, sale, sell_at))
        return ids

    async def set_sale(self, actor_id: str, waypoint: str, sale: str) -> None:
        """Switch who sells the site's yield (SetSale: from each extractor's next cycle)."""
        s = self.state(actor_id)
        site = s.site_of(waypoint)
        mode = site.mode if site is not None else None
        sell_at = self._sell_at(actor_id, waypoint, mode, sale, existing=True) if site and not site.sell_at else []
        await self._update(actor_id, SetSale(waypoint, sale, sell_at))

    def state(self, actor_id: str) -> ExtractionState:
        state = self._supervisor.get(actor_id)
        if state is None:
            raise NotAnExtraction(f"no actor {actor_id}")
        if not self._supervisor.is_running(actor_id):
            raise NotAnExtraction(f"actor {actor_id} is not running")
        return running_extraction(state)

    def _sell_at(self, actor_id: str, waypoint: str | None, mode: str | None, sale: str | None,
                 existing: bool = False) -> list[str]:
        """The markets a new site selling here or auto sells at, from the cache (none for an existing site unless
        `existing`)."""
        s = self.state(actor_id)
        if (sale or "").lower() not in (HERE, AUTO) or waypoint is None or (s.site_of(waypoint) and not existing):
            return []
        ctx = self._supervisor.ctx
        return resolve_sell_at(getattr(ctx.cache, "reader", None), s.system or system_of(waypoint), waypoint,
                               (mode or MINE).upper(), ctx.clock.now())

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
