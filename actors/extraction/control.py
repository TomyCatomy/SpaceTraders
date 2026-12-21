"""ExtractionControl: ships into and out of a running Extraction, as MultiShipControl does for pools."""
from collections.abc import Callable, Iterable, Mapping

from actors.extraction.changes import NotAnExtraction, running_extraction
from actors.extraction.closing import stranded
from actors.extraction.members import sell_at_for
from actors.extraction.modes import available_modes, check_available
from actors.extraction.moves import RemoveSite, SetSale
from actors.extraction.refusals import check_return
from actors.extraction.setsite import SetSite, given
from actors.extraction.site import AUTO, HERE, JETTISON, KEEP
from actors.extraction.state import ExtractionState
from actors.jobs import ShipInfo
from actors.members import MembersControl
from actors.multi_ship import AllocationError
from runtime.cache import system_of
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
                        mode: str | None = None, sale: str | None = None, drift: bool | None = None) -> list[str]:
        """Give `ships` `role` (at `site`, for every role but transport; a new site with `sale` here or auto only
        where a market nearby buys what it yields: NoSaleMarket). `drift`: a far site (reach.py: None finds out
        for these ships, AllocationError if they cannot get there). Returns the ships."""
        ids = _ids(ships)
        self.state(actor_id)
        return await self._members().add(actor_id, role, ids, site=site, mode=mode, sale=sale, drift=drift)

    async def remove_ships(self, actor_id: str, ships: str | Iterable[str]) -> list[str]:
        """Take ships out of every role. Returns those still finishing a cycle (leased until it ends)."""
        ids = _ids(ships)
        self.state(actor_id)
        return (await self._members().remove(actor_id, ships=ids)).finishing

    async def move_extractors(self, actor_id: str, ships: str | Iterable[str], waypoint: str,
                              mode: str | None = None, sale: str | None = None,
                              drift: bool | None = None) -> list[str]:
        """Extractors go on to the site at `waypoint` (a new site without a store if none; `sale` and `drift` as
        for add_ships) after their cycle."""
        ids = _ids(ships)
        self.state(actor_id)
        return await self._members().move(actor_id, ids, waypoint, mode=mode, sale=sale, drift=drift)

    async def remove_site(self, actor_id: str, waypoint: str) -> list[str]:
        """Wind the site down (RemoveSite). Returns the ships that go with it (extractors, store, surveyor)."""
        site = self.state(actor_id).site_of(waypoint)
        await self._update(actor_id, RemoveSite(waypoint))
        return [] if site is None else site.crew()

    def stranded(self, actor_id: str, ships: str | Iterable[str]) -> list[str]:
        """The stores and surveyors that would lose their site if `ships` were removed."""
        return stranded(self.state(actor_id), _ids(ships))

    async def set_sale(self, actor_id: str, waypoint: str, sale: str) -> None:
        """Switch who sells the site's yield (SetSale: from each extractor's next cycle)."""
        s = self.state(actor_id)
        site = s.site_of(waypoint)
        mode = site.mode if site is not None else None
        sell_at = self._sell_at(s, waypoint, mode, sale) if site and not site.sell_at else []
        await self._update(actor_id, SetSale(waypoint, sale, sell_at))

    async def set_site(self, actor_id: str, waypoint: str, sale: str | None = None, keep: list[str] | None = None,
                       prefer_goods: list[str] | None = None, goods: dict[str, str | None] | None = None,
                       backup: dict[str, str | None] | None = None, jettison: list[str] | None = None) -> None:
        """Change a site live, only what is given (SetSite): its `sale`, the goods with their own mode (`goods`, and
        `keep` / `jettison` lists, holding.py), the kept goods' `backup` and the surveyor's `prefer_goods`. A mode or
        backup the site's ships cannot use there is refused (ModeUnavailable, with the available ones as fix), as is
        any change that does not hold together; a refusal changes nothing."""
        s = self.state(actor_id)
        site = s.site_of(waypoint)
        if site is None:
            raise AllocationError(f"no site {waypoint} in extraction {actor_id}")
        new = {**given(goods), **{g.upper(): KEEP for g in keep or []}, **{g.upper(): JETTISON for g in jettison or []}}
        if new or given(backup):
            ctx = self._supervisor.ctx
            reader = getattr(ctx.cache, "reader", None)
            check_available(actor_id, site, new, given(backup), available_modes(s, site, reader, ctx.clock.now()))
        asked = {sale and sale.lower(), *new.values(), *given(backup).values()}
        fleet, reader = self._fleet(), getattr(self._supervisor.ctx.cache, "reader", None)
        check_return(actor_id, reader, s.system or system_of(waypoint), waypoint,
                     [fleet.get(x) for x in site.extractors], asked)
        needs = asked & {HERE, AUTO}
        sell_at = self._sell_at(s, waypoint, site.mode, HERE) if needs and not site.sell_at else []
        await self._update(actor_id, SetSite(waypoint, keep, prefer_goods, goods, backup, jettison, sale, sell_at))

    def state(self, actor_id: str) -> ExtractionState:
        state = self._supervisor.get(actor_id)
        if state is None:
            raise NotAnExtraction(f"no actor {actor_id}")
        if not self._supervisor.is_running(actor_id):
            raise NotAnExtraction(f"actor {actor_id} is not running")
        return running_extraction(state)

    def _sell_at(self, s: ExtractionState, waypoint: str, mode: str | None, sale: str | None) -> list[str]:
        """The markets an existing site switched to selling here or auto sells at, from the cache."""
        ctx = self._supervisor.ctx
        return sell_at_for(s, getattr(ctx.cache, "reader", None), ctx.clock.now(), waypoint, mode, sale, existing=True)

    def _members(self) -> MembersControl:
        return MembersControl(self._supervisor, self._fleet)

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
