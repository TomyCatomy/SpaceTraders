"""Ledger purchases and sales matched into lots (pure)."""
from datetime import datetime
from typing import Any

from runtime.trades.model import COMPLETED, Trade

TRADE_SOURCES = ("trade", "route_stop")
TRADE_KINDS = ("multi_ship", "trade")  # operations whose purchases, in rows without a source, are trades
OLD_FUEL_UNITS = 10  # a FUEL purchase without a source this large was cargo, not a refuel


def is_trade(row: Any) -> bool:
    """Whether a PURCHASE row bought goods to sell again."""
    if row.source is not None:
        return row.source in TRADE_SOURCES
    own = row.operation_id is None or row.operation_id == row.actor_id
    return row.actor_kind in TRADE_KINDS and own and (row.good != "FUEL" or row.units >= OLD_FUEL_UNITS)


class Lots:
    """Every lot, trading or not (other purchases take their own goods' sales); feed rows oldest first."""

    def __init__(self) -> None:
        self.all: list[tuple[Trade, bool]] = []  # (lot, is a trade)
        self.open: dict[tuple[str, str], list[tuple[Trade, bool]]] = {}  # (ship, good) -> oldest first

    def buy(self, row: Any) -> None:
        trade = is_trade(row)
        if row.good == "FUEL" and not trade:
            return  # a refuel: a cost (costs.py), not a lot
        lots = self.open.setdefault((row.ship, row.good), [])
        operation = row.operation_id or row.actor_id
        last = lots[-1] if lots else None
        if last and last[1] == trade and not last[0].units_sold and \
                (last[0].buy_waypoint, last[0].operation_id) == (row.waypoint, operation):
            lot = last[0]
        else:
            lot = Trade(ship=row.ship, good=row.good, units=0, buy_waypoint=row.waypoint, operation_id=operation,
                        operation_kind=row.actor_kind, opened_at=row.at)
            lots.append((lot, trade))
            self.all.append((lot, trade))
        lot.units += row.units
        lot.buy_cost -= row.amount
        lot.bought_at = row.at

    def sell(self, row: Any) -> None:
        """Units beyond what the open lots hold were not bought here (mined, found aboard): ignored."""
        lots = self.open.get((row.ship, row.good), [])
        left = row.units
        while left > 0 and lots:
            lot = lots[-1][0]
            units = min(left, lot.open_units)
            _sold(lot, units, round(row.amount * units / row.units), row.waypoint, row.at)
            left -= units
            if lot.open_units == 0:
                lot.stage, lot.net, lot.closed_at = COMPLETED, lot.sale_revenue - lot.buy_cost, row.at
                lots.pop()


def _sold(lot: Trade, units: int, revenue: int, waypoint: str, at: datetime) -> None:
    lot.units_sold += units
    lot.sale_revenue += revenue
    lot.sell_waypoint = waypoint
    lot.first_sold_at = lot.first_sold_at or at
