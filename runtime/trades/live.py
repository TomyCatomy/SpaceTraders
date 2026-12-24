"""What the running trade actors and route stops say of open trades (pure; states as JSON-ready dicts)."""
from typing import Any

from runtime.trades.model import BUYING, CARRYING, PLANNED, SELLING, Trade


def apply_live(trades: list[Trade], states: list[dict[str, Any]]) -> list[Trade]:
    """Set the stage of open trades; returns the planned ones (a plan with nothing bought yet) besides."""
    planned = []
    for state in states:
        node = state
        while node is not None:
            planned += _apply(trades, node, state.get("parent_id") or state.get("actor_id"))
            node = node.get("sub")
    return planned


def _apply(trades: list[Trade], node: dict[str, Any], operation: str | None) -> list[Trade]:
    if node.get("kind") == "trade" and node.get("plan") and node.get("status") not in ("DONE", "FAILED", "CANCELLED"):
        plan = node["plan"]
        stage = SELLING if node.get("selling") else BUYING
        return _mark(trades, node["ship"], plan["good"], stage, plan["units"], plan["buy_market"],
                     plan["sell_market"], operation)
    if node.get("kind") == "route_stop" and node.get("buying"):
        next_ = node["buying"]
        return _mark(trades, node["ship"], next_["good"], BUYING, next_["units"], next_["bought_at"],
                     next_["sell_at"], operation)
    return []


def _mark(trades: list[Trade], ship: str, good: str, stage: str, units: int, buy: str, sell: str,
          operation: str | None) -> list[Trade]:
    found = [t for t in trades if (t.ship, t.good) == (ship, good) and t.stage in (CARRYING, SELLING, BUYING)]
    for trade in found:
        trade.stage = SELLING if trade.units_sold else stage
        trade.sell_waypoint = trade.sell_waypoint or sell
    if found or stage != BUYING:
        return []
    return [Trade(ship=ship, good=good, stage=PLANNED, units=units, buy_waypoint=buy, sell_waypoint=sell,
                  operation_id=operation, operation_kind="trade")]
