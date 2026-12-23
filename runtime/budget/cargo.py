"""The goods aboard that count towards a budget: what was paid for them, by who bought them (specs.py)."""
from datetime import datetime, timedelta
from typing import Any

from runtime.budget.specs import BudgetSpec

WINDOW = timedelta(hours=3)


def cargo_value(reader: Any, spec: BudgetSpec, now: datetime, ships: list[str], destinations: dict[str, str],
                per_unit: float | None = None) -> int:
    """The cost of the goods aboard `ships` that `spec.cargo_kinds` bought, and of those `profit_cargo_kinds`
    bought whose destination (`destinations`: ship -> market) pays more than they cost, load by load. With
    `per_unit`, a ship counts at most its hold at that price: a dear load never stands in for another ship's cash."""
    kinds = {*spec.cargo_kinds, *spec.profit_cargo_kinds}
    bought = [e for e in reader.ledger(now - WINDOW, limit=None)
              if e.kind == "PURCHASE" and e.units and e.good != "FUEL" and e.actor_kind in kinds]
    totals: dict[tuple[str, str], list] = {}
    for e in bought:
        total = totals.setdefault((e.ship, e.good), [0, 0, e.actor_kind])
        total[0] -= e.amount
        total[1] += e.units
    value = 0.0
    for ship in ships:
        seen, aboard = reader.ship(ship), 0.0
        for item in [] if seen is None else seen.value.cargo.inventory:
            paid, units, kind = totals.get((ship, item.symbol), (0, 0, None))
            if not units:
                continue
            cost = paid / units
            if kind in spec.profit_cargo_kinds and _sells_at(reader, destinations.get(ship), item.symbol) <= cost:
                continue
            aboard += item.units * cost
        if seen is not None and per_unit is not None:
            aboard = min(aboard, seen.value.cargo.capacity * per_unit)
        value += aboard
    return round(value)


def unit_price(reader: Any, now: datetime, system: str, kinds: list[str]) -> float | None:
    """The average price per unit (FUEL aside) the actors of `kinds` paid in the last WINDOW; while they bought
    nothing, the average price of the goods sold in `system`. None while no price is known."""
    bought = [e for e in reader.ledger(now - WINDOW, limit=None)
              if e.kind == "PURCHASE" and e.units and e.good != "FUEL" and e.actor_kind in kinds]
    if bought:
        return -sum(e.amount for e in bought) / sum(e.units for e in bought)
    prices = [p.purchase_price for p in reader.system_prices(system) if p.good != "FUEL"]
    return sum(prices) / len(prices) if prices else None


def _sells_at(reader: Any, market: str | None, good: str) -> int:
    seen = None if market is None else reader.market(market)
    goods = (seen.market.tradeGoods if seen else None) or []
    return next((g.sellPrice for g in goods if g.symbol == good), 0)
