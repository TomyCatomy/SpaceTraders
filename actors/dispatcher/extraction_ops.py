"""The extraction commands: ships into and out of a running Extraction (actors/extraction, ExtractionControl)."""
from actors.dispatcher.holds import _Holds
from actors.extraction import ExtractionControl
from actors.multi_ship import AllocationError
from runtime.control import AddExtractionShips, MoveExtractors, RemoveExtractionShips, SetExtractionSale


class _ExtractionOps(_Holds):
    """Dispatcher layer: AddExtractionShips, RemoveExtractionShips, MoveExtractors (with the last scan as the fleet)
    and SetExtractionSale.
    Removed ships are held first (unless `hold` is false), so the dispatcher never assigns them once they leave."""

    def _extraction_control(self, fleet=None) -> ExtractionControl:
        """Over the dispatcher's last scan, or the given `fleet` function."""
        return ExtractionControl(self._supervisor, fleet or (lambda: self._dispatcher_state().ships))

    async def _add_extraction_ships(self, command: AddExtractionShips):
        control = self._extraction_control()
        await control.add_ships(command.actor_id, command.role, command.ships, command.site, command.mode,
                                command.sale)
        await self._release(command.ships)
        return self._done(command.ships, command.actor_id, self._supervisor.get(command.actor_id))

    async def _remove_extraction_ships(self, command: RemoveExtractionShips):
        self._known(command.ships)
        held = await self._hold(command.ships) if command.hold else []
        try:
            finishing = await self._extraction_control().remove_ships(command.actor_id, command.ships)
        except AllocationError:
            await self._release(held)
            raise
        return self._done(command.ships, command.actor_id, self._supervisor.get(command.actor_id), finishing)

    async def _move_extractors(self, command: MoveExtractors):
        control = self._extraction_control()
        await control.move_extractors(command.actor_id, command.ships, command.waypoint, command.mode,
                                      command.sale)
        return self._done(command.ships, command.actor_id, self._supervisor.get(command.actor_id))

    async def _set_extraction_sale(self, command: SetExtractionSale):
        await self._extraction_control().set_sale(command.actor_id, command.site, command.sale)
        return self._done([], command.actor_id, self._supervisor.get(command.actor_id))
