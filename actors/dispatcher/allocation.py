"""Manual allocation of ships to pools: StartPool (the other pool commands are in members.py)."""
import logging

from actors.dispatcher.members import _inits, _Members
from actors.multi_ship import AllocationError, MultiShipControl, ShipPrerequisites
from runtime.control import StartPool
from runtime.parts import load_state

log = logging.getLogger(__name__)


class _Allocation(_Members):
    """Dispatcher layer: StartPool, over `MultiShipControl` with the dispatcher's last scan as the fleet."""

    def _pool_control(self, fleet=None) -> MultiShipControl:
        """Over the dispatcher's last scan, or the given `fleet` function."""
        return MultiShipControl(self._supervisor, fleet or (lambda: self._dispatcher_state().ships))

    async def _start_pool(self, command: StartPool):
        template = load_state(command.template)
        prerequisites = ShipPrerequisites.model_validate(command.prerequisites)
        inits = _inits(command.inits)
        if inits and not command.cyclical:
            raise AllocationError("inits need a cyclical pool (cyclical: true)")
        control = self._pool_control()
        actor_id = (control.start_cyclical(template, prerequisites, command.ships, inits) if command.cyclical
                    else control.start(template, prerequisites, command.ships))
        await self._release(command.ships)
        return self._done(command.ships, actor_id, self._supervisor.get(actor_id))
