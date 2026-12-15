"""Moving members between operations, or between the sites of one (MoveShips and MoveMembers)."""
import asyncio
import logging

from actors.dispatcher.members import _inits, _Members
from actors.multi_ship import AllocationError
from runtime.control import CommandResult, MoveMembers, MoveShips
from runtime.events import EventType

log = logging.getLogger(__name__)


class _Moves(_Members):
    """Dispatcher layer: `_move_members` (the one move, any kind) and `_move_ships` (the pool form, converted). Hold,
    remove, add to the target, lift the hold. Ships finishing a task (`finish_task`) are removed at once but added in
    the background when their copy ends. If the removal fails the hold is undone; if the add fails the ships stay
    held, out of both operations."""

    async def _move_ships(self, command: MoveShips) -> CommandResult:
        return await self._move_members(MoveMembers(
            operation_id=command.from_actor_id, to=command.to_actor_id, ships=command.ships, count=command.count,
            finish_task=command.allow_finish_task, inits=command.inits))

    async def _move_members(self, command: MoveMembers) -> CommandResult:
        if command.to is None or command.to == command.operation_id:
            return await self._move_within(command)
        control = self._members_control()
        ships = control.pick(command.operation_id, command.role, command.ships, command.count)
        control.check_add(command.to, command.to_role, ships, site=command.site, **_add_args(command))
        removal = await self._remove_held(command.operation_id, ships, command.finish_task)
        finishing = self._finishing(removal, ships)
        if finishing:
            self._in_background(self._complete_move(command, ships, removal.copies))
            return self._done(ships, command.to, finishing=finishing)
        await self._add_moved(command, ships)
        return self._done(ships, command.to, self._supervisor.get(command.to))

    async def _move_within(self, command: MoveMembers) -> CommandResult:
        if command.site is None:
            raise AllocationError("give `to` (another operation) or `site` (another site of this one)")
        control = self._members_control()
        ships = control.pick(command.operation_id, command.role, command.ships, command.count)
        await control.move(command.operation_id, ships, command.site, mode=command.mode, sale=command.sale,
                           drift=command.drift)
        return self._done(ships, command.operation_id, self._supervisor.get(command.operation_id))

    async def _add_moved(self, command: MoveMembers, ships: list[str]) -> None:
        await self._members_control().add(command.to, command.to_role, ships, site=command.site,
                                          **_add_args(command))
        await self._release(ships)

    async def _complete_move(self, command: MoveMembers, ships: list[str], copies: list[str]) -> None:
        """Wait for the removed ships' copies to end, then add the ships; reported as an event either way."""
        detail = {"ships": ships, "from": command.operation_id, "to": command.to}
        try:
            await asyncio.gather(*(self._supervisor.wait(copy) for copy in copies), return_exceptions=True)
            await self._add_moved(command, ships)
        except Exception as error:  # noqa: BLE001 - reported as an event; the ships stay held
            log.warning("move_ships %s failed: %s", detail, error)
            self._supervisor.emit(EventType.ALLOCATION_FAILED, self._dispatcher_state(),
                                  detail={**detail, "error": f"{type(error).__name__}: {error}"})
            return
        self._supervisor.emit(EventType.SHIPS_MOVED, self._dispatcher_state(), detail=detail)


def _add_args(command: MoveMembers) -> dict:
    return {"mode": command.mode, "sale": command.sale, "drift": command.drift,
            "inits": _inits(command.inits) or None}
