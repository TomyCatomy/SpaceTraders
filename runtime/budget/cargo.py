"""The goods aboard that count towards a budget: what was paid for them, by who bought them (specs.py)."""
from datetime import datetime, timedelta
from typing import Any

from runtime.budget.specs import BudgetSpec

WINDOW = timedelta(hours=3)


def cargo_value(reader: Any, spec: BudgetSpec, now: datetime, ships: list[str], destinations: dict[str, str]) -> int:
    """The cost of the goods aboard `ships` that `spec.cargo_kinds` bought, and of those `profit_cargo_kinds`
    bought whose destination (`destinations`: ship -> market) pays more than they cost, load by load."""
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
        seen = reader.ship(ship)
        for item in [] if seen is None else seen.value.cargo.inventory:
            paid, units, kind = totals.get((ship, item.symbol), (0, 0, None))
            if not units:
                continue
            cost = paid / units
            if kind in spec.profit_cargo_kinds and _sells_at(reader, destinations.get(ship), item.symbol) <= cost:
                continue
            value += item.units * cost
    return round(value)


def _sells_at(reader: Any, market: str | None, good: str) -> int:
    seen = None if market is None else reader.market(market)
    goods = (seen.market.tradeGoods if seen else None) or []
    return next((g.sellPrice for g in goods if g.symbol == good), 0)
