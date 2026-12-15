"""Ship orders: `BuyShipsOrder` (buy, then hand each ship to its user) and the open orders' view."""
from typing import Any

from actors.buy_ships import BuyShipsState, order_view
from actors.dispatcher.handover_recovery import _HandoverRecovery
from actors.dispatcher.receivers import ReceiverRefuses, UnknownReceiver, check_then, then_entries
from actors.multi_ship import AllocationError, UnknownShip
from runtime.control import BuyShipsOrder, CommandResult, ErrorKind
from runtime.leases import LeaseConflict


class _Orders(_HandoverRecovery):
    """Dispatcher layer: `_order(command)` and `orders()`."""

    async def _order(self, command: BuyShipsOrder) -> CommandResult:
        """Check `then` and the presence ship, then start a BuyShips actor for the order (nothing is bought before)."""
        try:
            for then in then_entries(command.then):
                check_then(then, self._supervisor, self._jobs)
            if command.ship is not None:
                self._known([command.ship])
            state = _order_state(command)
            self._supervisor.add(state)
        except (AllocationError, LeaseConflict, ValueError) as error:
            return CommandResult(ok=False, error=f"{type(error).__name__}: {error}", error_kind=_kind(error))
        return CommandResult(ok=True, actor_id=state.actor_id, actor_ids=[state.actor_id],
                             state=state.model_dump(mode="json"))

    def orders(self, finished: bool = False) -> list[dict[str, Any]]:
        """Every running ship order (BuyShips actor), with what each bought ship was handed to; with `finished` the
        finished ones too, oldest first."""
        states = self._supervisor.store.load() if finished else self._supervisor.running()
        live = [self._supervisor.get(s.actor_id) or s for s in states if isinstance(s, BuyShipsState)]
        return [order_view(state) for state in live]


def _order_state(command: BuyShipsOrder) -> BuyShipsState:
    extra = {} if command.time_value is None else {"time_value": command.time_value}
    return BuyShipsState(order={command.ship_type: command.count}, shipyard=command.shipyard, system=command.system,
                         ship=command.ship, credit_reserve=command.credit_reserve, max_unit_price=command.max_price,
                         then=command.then, delivery=command.delivery, deliver_to=command.deliver_to, **extra)


def _kind(error: Exception) -> ErrorKind:
    if isinstance(error, (UnknownReceiver, UnknownShip)):
        return ErrorKind.NOT_FOUND
    if isinstance(error, (ReceiverRefuses, LeaseConflict)):
        return ErrorKind.CONFLICT
    return ErrorKind.INVALID
