"""The loss cap's two measures (pure over a cache reader): what the operation has lost, and the dearest unit its buyers
may buy."""
import math
from typing import Any


def ledger_loss(reader: Any, root: str, good: str) -> int | None:
    """Credits the top-level actor `root` has lost on `good`: its ledger's net (fuel, jumps and the rest included) less
    the cost of the units bought and not sold yet (still aboard or on their way, no loss until they sell), at the
    average price paid. None without a ledger (no cache); a profit is a negative loss."""
    if reader is None or not hasattr(reader, "ledger_groups"):
        return None
    rows = _own_rows(reader, ["actor_id", "kind", "good"], root, good)
    bought = next((g for g in rows if g.keys["kind"] == "PURCHASE" and g.keys["good"] == good), None)
    sold = next((g for g in rows if g.keys["kind"] == "SELL" and g.keys["good"] == good), None)
    unsold = 0.0
    if bought is not None and bought.units > 0:
        unsold = bought.spending * max(0.0, 1 - (0 if sold is None else sold.units) / bought.units)
    return round(-sum(g.net for g in rows) - unsold)


def loss_at_risk(reader: Any, root: str, good: str) -> int | None:
    """Credits the top-level actor `root` has spent on `good` and its trips and not earned back: the ledger's net as a
    loss with the units bought and not sold yet at their cost (they may still sell for less). None without a ledger."""
    if reader is None or not hasattr(reader, "ledger_groups"):
        return None
    rows = _own_rows(reader, ["actor_id", "good"], root, good)
    return round(-sum(g.net for g in rows))


def _own_rows(reader: Any, by: list[str], root: str, good: str) -> list:
    """`root`'s ledger rows that count for supplying `good` (not its trades along trips in other goods)."""
    ours = (good, "FUEL", "ANTIMATTER", None)
    return [g for g in reader.ledger_groups(by).rows if g.keys["actor_id"] == root and g.keys["good"] in ours]


def sell_price(reader: Any, market: str, good: str, system: str) -> int | None:
    """What `market` last paid per unit of `good` as the cache knows it (our own sales keep it current)."""
    if reader is None or not hasattr(reader, "prices"):
        return None
    return next((p.sell_price for p in reader.prices(good, system=system) if p.market == market), None)


def buy_limit(price: int | None, max_loss_per_unit: int, fuel_per_unit: float) -> int | None:
    """The dearest purchase price at which a unit still sells within `max_loss_per_unit`: the market's `price` plus
    the loss allowed, less the fuel it takes to carry a unit (None: the market's price is not known)."""
    return None if price is None else math.floor(price + max_loss_per_unit - fuel_per_unit)
