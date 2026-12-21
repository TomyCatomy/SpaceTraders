"""The manual allocation commands, routed to their handlers; errors become `CommandResult`s with an `ErrorKind`."""
import asyncio

from pydantic import ValidationError

from actors.dispatcher.targets import _Targets
from actors.multi_ship import (
    AllocationError,
    NotAPool,
    NotEnoughShips,
    ShipAlreadyHeld,
    ShipLeased,
    ShipNotHeld,
    UnknownShip,
)
from actors.operations.errors import RoleFull
from runtime.control import CommandResult, Conflict, ErrorKind
from runtime.state.members import ReceiverRefuses, RoleNotLive

_CONFLICTS = (Conflict, NotAPool, NotEnoughShips, ReceiverRefuses, RoleFull, RoleNotLive, ShipAlreadyHeld,
              ShipLeased, ShipNotHeld)


class _Manual(_Targets):
    """Dispatcher layer: `_allocate(command)` for the hold, site and operation commands (runtime/control)."""

    def _init_manual(self) -> None:
        self._moves: set[asyncio.Task] = set()  # background move_ships (allow_finish_task)

    async def _allocate(self, command) -> CommandResult:
        handler = {"hold_ships": self._hold_ships, "release_ships": self._release_ships,
                   "set_extraction_sale": self._set_extraction_sale,
                   "remove_extraction_site": self._remove_extraction_site,
                   "start_operation": self._start_operation, "add_members": self._add_members,
                   "remove_members": self._remove_members, "move_members": self._move_members,
                   "stop_operation": self._stop_operation,
                   "update_operation": self._update_operation}[command.type]
        try:
            return await handler(command)
        except (AllocationError, ValidationError, LookupError, ValueError) as error:
            return self._refuse(error, command, self._error_kind(error, command), actor_id=_actor_of(command))

    def _error_kind(self, error: Exception, command) -> ErrorKind:
        names = ("actor_id", "from_actor_id", "to_actor_id", "operation_id", "to")
        named = [getattr(command, name, None) for name in names]
        if isinstance(error, UnknownShip) or (
                isinstance(error, NotAPool) and any(a and self._supervisor.get(a) is None for a in named)):
            return ErrorKind.NOT_FOUND
        if isinstance(error, _CONFLICTS):
            return ErrorKind.CONFLICT
        return ErrorKind.INVALID  # PrerequisitesNotMet, a bad template, init or job, ...


def _actor_of(command) -> str | None:
    return (getattr(command, "actor_id", None) or getattr(command, "from_actor_id", None)
            or getattr(command, "operation_id", None))
