"""The extraction site commands: a site's sale mode, and winding a site down (the extraction's own, not members)."""
from actors.dispatcher.members import _Members
from actors.extraction import ExtractionControl
from actors.multi_ship import AllocationError
from runtime.control import RemoveExtractionSite, SetExtractionSale


class _SiteOps(_Members):
    """Dispatcher layer: SetExtractionSale and RemoveExtractionSite (with the last scan as the fleet). The site's
    crew is held first (unless `hold` is false), so the dispatcher never assigns them once they leave."""

    def _extraction_control(self) -> ExtractionControl:
        return ExtractionControl(self._supervisor, lambda: self._dispatcher_state().ships)

    async def _set_extraction_sale(self, command: SetExtractionSale):
        await self._extraction_control().set_site(
            command.actor_id, command.site, command.sale, command.keep, command.prefer_goods, command.goods,
            command.backup, command.jettison)
        return self._done([], command.actor_id, self._supervisor.get(command.actor_id))

    async def _remove_extraction_site(self, command: RemoveExtractionSite):
        control = self._extraction_control()
        site = control.state(command.actor_id).site_of(command.site)
        held = await self._hold(site.crew()) if command.hold and site is not None else []
        try:
            gone = await control.remove_site(command.actor_id, command.site)
        except AllocationError:
            await self._release(held)
            raise
        return self._done(gone, command.actor_id, self._supervisor.get(command.actor_id))
