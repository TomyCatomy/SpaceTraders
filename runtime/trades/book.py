"""The log put together from ledger rows, holds and running actors."""
from typing import Any

from runtime.trades.costs import share_costs
from runtime.trades.held import Holds, abandon
from runtime.trades.live import apply_live
from runtime.trades.lots import Lots, is_trade
from runtime.trades.model import SELLING, Trade


def trade_log(rows: list[Any], held: Holds, live: list[dict[str, Any]]) -> list[Trade]:
    """`rows`: the ledger's PURCHASE, SELL and JUMP rows, oldest first. Newest trades first, planned ones ahead."""
    lots, costs = Lots(), []
    for row in rows:
        if row.kind == "JUMP" or (row.kind == "PURCHASE" and row.good == "FUEL" and not is_trade(row)):
            costs.append(row)
        elif row.units > 0 and row.kind == "PURCHASE":
            lots.buy(row)
        elif row.units > 0 and row.kind == "SELL":
            lots.sell(row)
    abandon(lots, held)
    trades = [lot for lot, trade in lots.all if trade]
    for lot in trades:
        if lot.closed_at is None and lot.units_sold:
            lot.stage = SELLING
    planned = apply_live(trades, live)
    share_costs(trades, costs)
    return planned + trades[::-1]
