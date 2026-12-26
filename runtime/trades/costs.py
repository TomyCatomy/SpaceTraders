"""Refuels and jumps split among the ship's trades open at the time (pure)."""
from typing import Any

from runtime.trades.model import Trade


def share_costs(trades: list[Trade], costs: list[Any]) -> None:
    """`costs`: ledger rows (refuels and jumps). Each is split evenly over the trades of its ship then open."""
    by_ship: dict[str, list[Trade]] = {}
    for trade in trades:
        by_ship.setdefault(trade.ship, []).append(trade)
    for row in costs:
        live = [t for t in by_ship.get(row.ship, [])
                if t.opened_at <= row.at and (t.closed_at is None or row.at <= t.closed_at)]
        field = "jump_cost" if row.kind == "JUMP" else "fuel_cost"
        for index, trade in enumerate(live):
            share = -row.amount // len(live) + (index < -row.amount % len(live))
            setattr(trade, field, getattr(trade, field) + share)
