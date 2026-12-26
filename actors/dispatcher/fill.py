"""Filling targets: an operation below its target gets idle ships that fit, else one purchase handed to it."""
from datetime import datetime, timedelta

from actors.automation import Target, shortfalls
from actors.buy_ships import BuyShipsState
from actors.dispatcher.chosen import Chosen
from actors.dispatcher.join import can_take, default_role, operations_of
from actors.dispatcher.policy import DispatcherState, JoinChoice
from actors.jobs import ShipInfo
from runtime.state import BaseState, HandActor
from runtime.supervisor import Supervisor

RETRY_BUY = timedelta(minutes=10)  # after a purchase that left the shortfall: no new one for this long


def incoming(s: DispatcherState, operation: str, default: str | None) -> dict[str, int]:
    """Role -> ships bought for the operation that are being handed over."""
    found: dict[str, int] = {}
    for record in s.handovers.values():
        if getattr(record.then, "actor", None) == operation:
            role = getattr(record.then, "role", None) or default or ""
            found[role] = found.get(role, 0) + 1
    return found


def settle_targets(s: DispatcherState, supervisor: Supervisor, now: datetime) -> None:
    """Drop the targets of finished operations; note how each open purchase ended (a failed or skipped one blocks
    the next for `RETRY_BUY` and shows as the target's `last_error`)."""
    live = {st.actor_id for st in supervisor.running()}
    for operation in [o for o in s.targets if o not in live]:
        del s.targets[operation]
    for target in s.targets.values():
        if target.retry_at is not None and target.retry_at <= now and not target.order:
            target.last_error = target.retry_at = None  # tried again from the next scan
        order = supervisor.get(target.order) if target.order else None
        if target.order and (order is None or order.finished):
            target.order = None
            _ended(target, order, now)


def _ended(target: Target, order: BaseState | None, now: datetime) -> None:
    why = "; ".join(order.skipped.values()) or order.last_error if isinstance(order, BuyShipsState) else None
    target.last_error = why
    target.retry_at = now + RETRY_BUY if why else None


def fill_target(s: DispatcherState, supervisor: Supervisor, idle: dict[str, ShipInfo], now: datetime
                ) -> Chosen | None:
    """The first target shortfall that an idle ship fits (join) or that a purchase can fill, else None."""
    for state in operations_of(supervisor):
        target = s.targets.get(state.actor_id)
        role = default_role(state)
        if target is None or target.order or role is None:
            continue
        missing = shortfalls(target, state.members(), incoming(s, state.actor_id, role), role)
        if not missing:
            continue
        for name, count in missing.items():
            if (found := _idle_fit(s, supervisor, state, name, idle)) is not None:
                return Chosen(join=JoinChoice(ship=found, operation=state.actor_id, role=name),
                              target=state.actor_id)
            if target.buy is not None and (target.retry_at is None or target.retry_at <= now):
                return Chosen(state=_purchase(target, state.actor_id, name, count), job="buy",
                              target=state.actor_id)
    return None


def _idle_fit(s: DispatcherState, supervisor: Supervisor, state: BaseState, role: str,
              idle: dict[str, ShipInfo]) -> str | None:
    """An idle ship the role takes (none that a `hold` rule protects): in a system the operation already works in
    first, then by name."""
    here = {s.ships[m.ship].system for m in state.members() if m.ship in s.ships}
    ordered = sorted(idle.values(), key=lambda ship: (ship.system not in here, ship.symbol))
    free = (ship for ship in ordered if not s.policy.holds(ship))
    return next((ship.symbol for ship in free if can_take(s, supervisor, state, role, ship.symbol)), None)


def _purchase(target: Target, operation: str, role: str, count: int) -> BuyShipsState:
    buy = target.buy
    return BuyShipsState(order={buy.ship_type: count}, max_unit_price=buy.max_price,
                         shipyard=buy.shipyard, system=buy.system, then=HandActor(actor=operation, role=role))
