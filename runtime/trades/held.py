"""Open lots against the cached holds: what is no longer aboard left without a sale."""
from datetime import datetime, timedelta

from runtime.trades.lots import Lots
from runtime.trades.model import ABANDONED, Trade

SETTLE = timedelta(seconds=5)  # a hold read this soon after a movement may not show it

Holds = dict[str, tuple[dict[str, int], datetime]]  # ship -> (good -> units aboard, when the hold was last seen)


def abandon(lots: Lots, held: Holds) -> None:
    """The newest lots are taken to be the ones aboard; a lot the hold no longer covers in full is abandoned."""
    for (ship, good), open_lots in lots.open.items():
        if ship not in held:
            continue
        cargo, seen = held[ship]
        aboard = cargo.get(good, 0)
        for lot, _ in reversed(open_lots):
            if aboard < lot.open_units and seen > _last(lot) + SETTLE:
                lot.stage, lot.net, lot.closed_at = ABANDONED, lot.sale_revenue - lot.buy_cost, _last(lot)
            aboard = max(0, aboard - lot.open_units)


def _last(lot: Trade) -> datetime:
    return max(t for t in (lot.bought_at, lot.first_sold_at) if t is not None)
