"""What the goods aboard cost, from our purchases: the cap on a sale's loss rests on it."""
from scripts.common.haul.hq import HaulHq
from scripts.common.haul.record import Haul


def paid(trades: list) -> dict[str, int]:
    """good -> what a unit of it cost."""
    goods = {e.good for e in trades}
    return {g: round(-sum(e.amount for e in trades if e.good == g)
                     / max(1, sum(e.units for e in trades if e.good == g))) for g in goods}


async def fill_costs(hq: HaulHq, haul: Haul, cargo: dict[str, int]) -> None:
    """The cost of goods the haul has none for (bought by a trade pool, or a lost record): the average of the ship's
    last purchases of the good, as many units as are aboard. A good it never bought stays of unknown cost."""
    for good, units in cargo.items():
        if good not in haul.paid:
            found = _latest(await hq.ledger(kind="PURCHASE", ship=haul.ship, good=good), units)
            haul.paid = {**haul.paid, **paid(found)}


def _latest(rows: list, units: int) -> list:
    """The newest of `rows` (newest first) that make up `units`."""
    found = []
    for row in rows:
        if units <= 0:
            break
        found.append(row)
        units -= row.units
    return found
