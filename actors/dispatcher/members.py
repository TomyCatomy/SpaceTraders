"""Ships into, out of and between operations through their members protocol (actors/members), whatever the kind."""
import asyncio
import logging

from actors.dispatcher.holds import _Holds
from actors.members import MembersControl
from actors.multi_ship import AllocationError
from runtime.control import (
    AddExtractionShips,
    AddShips,
    MoveExtractors,
    MoveShips,
    RemoveExtractionShips,
    RemoveShips,
)
from runtime.events import EventType
from runtime.leases import ship_lease
from runtime.parts import load_state
from runtime.state.members import Removal

log = logging.getLogger(__name__)


class _Members(_Holds):
    """Dispatcher layer: the add, remove and move commands (pool and extraction forms alike), over `MembersControl`
    with the dispatcher's last scan as the fleet. Ships taken out are held while they are moved, so the dispatcher
    never assigns them in between."""
    _moves: set[asyncio.Task]

    def _members_control(self, fleet=None) -> MembersControl:
        """Over the dispatcher's last scan, or the given `fleet` function."""
        return MembersControl(self._supervisor, fleet or (lambda: self._dispatcher_state().ships))

    async def _add_ships(self, command: AddShips):
        await self._members_control().add(command.actor_id, None, command.ships, inits=_inits(command.inits) or None)
        return await self._added(command.ships, command.actor_id)

    async def _add_extraction_ships(self, command: AddExtractionShips):
        await self._members_control().add(command.actor_id, command.role, command.ships, site=command.site,
                                          mode=command.mode, sale=command.sale, drift=command.drift)
        return await self._added(command.ships, command.actor_id)

    async def _added(self, ships: list[str], actor_id: str):
        await self._release(ships)
        return self._done(ships, actor_id, self._supervisor.get(actor_id))

    async def _move_extractors(self, command: MoveExtractors):
        await self._members_control().move(command.actor_id, command.ships, command.waypoint, mode=command.mode,
                                           sale=command.sale, drift=command.drift)
        return self._done(command.ships, command.actor_id, self._supervisor.get(command.actor_id))

    async def _remove_ships(self, command: RemoveShips):
        ships = self._members_control().pick(command.actor_id, ships=command.ships, count=command.count)
        removal = await self._remove_held(command.actor_id, ships, command.allow_finish_task, command.hold)
        return self._done(ships, command.actor_id, self._supervisor.get(command.actor_id),
                          self._finishing(removal, ships))

    async def _remove_extraction_ships(self, command: RemoveExtractionShips):
        self._known(command.ships)
        removal = await self._remove_held(command.actor_id, command.ships, False, command.hold)
        return self._done(command.ships, command.actor_id, self._supervisor.get(command.actor_id),
                          self._finishing(removal, command.ships))

    async def _remove_held(self, actor_id: str, ships: list[str], allow_finish_task: bool, hold: bool = True,
                           lend: bool = False) -> Removal:
        """Hold `ships` (and the members that lose their reason to stay without them), then take them out without
        waiting for tasks (`lend`: as lent out); a refused removal lifts the hold."""
        control = self._members_control()
        held = await self._hold([*ships, *control.dependents(actor_id, ships)]) if hold else []
        try:
            return await control.remove(actor_id, ships=ships, finish_task=allow_finish_task, wait=False, lend=lend)
        except AllocationError:
            await self._release(held)
            raise

    async def _move_ships(self, command: MoveShips):
        """Hold, remove, add to the target, lift the hold. Ships finishing a task (`allow_finish_task`) are removed at
        once but added in the background when their copy ends. If the removal fails the hold is undone; if the add
        fails the ships stay held, out of both operations."""
        control = self._members_control()
        ships = control.pick(command.from_actor_id, ships=command.ships, count=command.count)
        control.check_add(command.to_actor_id, None, ships, inits=_inits(command.inits) or None)
        removal = await self._remove_held(command.from_actor_id, ships, command.allow_finish_task)
        finishing = self._finishing(removal, ships)
        if finishing:
            self._in_background(self._complete_move(command, ships, removal.copies))
            return self._done(ships, command.to_actor_id, finishing=finishing)
        await self._add_moved(command, ships)
        return self._done(ships, command.to_actor_id, self._supervisor.get(command.to_actor_id))

    def _in_background(self, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self._moves.add(task)
        task.add_done_callback(self._moves.discard)

    async def _add_moved(self, command: MoveShips, ships: list[str]) -> None:
        await self._members_control().add(command.to_actor_id, None, ships, inits=_inits(command.inits) or None)
        await self._release(ships)

    async def _complete_move(self, command: MoveShips, ships: list[str], copies: list[str]) -> None:
        """Wait for the removed ships' copies to end, then add the ships; reported as an event either way."""
        detail = {"ships": ships, "from": command.from_actor_id, "to": command.to_actor_id}
        try:
            await asyncio.gather(*(self._supervisor.wait(copy) for copy in copies), return_exceptions=True)
            await self._add_moved(command, ships)
        except Exception as error:  # noqa: BLE001 - reported as an event; the ships stay held
            log.warning("move_ships %s failed: %s", detail, error)
            self._supervisor.emit(EventType.ALLOCATION_FAILED, self._dispatcher_state(),
                                  detail={**detail, "error": f"{type(error).__name__}: {error}"})
            return
        self._supervisor.emit(EventType.SHIPS_MOVED, self._dispatcher_state(), detail=detail)

    def _finishing(self, removal: Removal, ships: list[str]) -> list[str]:
        """Removed ships still busy: what the operation says, else those still leased (their copy is finishing)."""
        if removal.finishing is not None:
            return removal.finishing
        leases = self._supervisor.leases.snapshot()
        return [ship for ship in ships if leases.get(ship_lease(ship))]


def _inits(inits: dict[str, dict]) -> dict:
    return {ship: load_state(init) for ship, init in inits.items()}
