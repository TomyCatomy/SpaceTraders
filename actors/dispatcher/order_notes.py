"""The ship orders an operation bought with, kept on its record (the order list is pruned once they end)."""
from actors.buy_ships.summary import order_summary
from actors.dispatcher.policy import DispatcherState
from runtime.supervisor import Supervisor


def note_orders(s: DispatcherState, supervisor: Supervisor) -> None:
    """Copy each operation's orders (yard, ships bought, prices) onto its record while the orders are known."""
    for operation_id, orders in s.operation_orders.items():
        record = s.operations.get(operation_id)
        if record is None:
            continue
        seen = {o["id"]: o for o in record.orders}
        seen.update({order: order_summary(order, supervisor.get(order)) for order in orders
                     if supervisor.get(order) is not None})
        if list(seen.values()) != record.orders:
            s.operations[operation_id] = record.model_copy(update={"orders": list(seen.values())})
