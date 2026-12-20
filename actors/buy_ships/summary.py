"""A ship order in short, for the operation it buys for: where it buys and what each ship cost."""
from typing import Any

from runtime.state import BaseState


def order_summary(order_id: str, state: BaseState | None) -> dict[str, Any]:
    """The order's id, status, shipyard per type (`yards`), and each ship bought (`symbol`, `shipyard`, `price`).
    An order no longer known is just its id."""
    if state is None or not hasattr(state, "bought"):
        return {"id": order_id, "status": None, "yards": {}, "bought": [], "spent": 0}
    return {"id": order_id, "status": state.status.value, "yards": dict(state.yards), "spent": state.spent,
            "bought": [{"symbol": b.symbol, "ship_type": b.ship_type, "shipyard": b.shipyard, "price": b.price,
                        "estimated": b.estimated} for b in state.bought]}
