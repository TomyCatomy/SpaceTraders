"""
Our own effect on prices, applied to known quotes before planning (pure, apart from reading its two sources).

A cached quote is what a market showed when it was read. Since then we may have traded there (the ledger has every
transaction), and other trade actors may be on their way to (their plans, bought but not sold, or not yet bought).
Each `tradeVolume` worth of units bought moves the market's prices up by `price_step`, each one sold down by it (the
same model as `trade_units`; a market's purchase and sell prices move together). A quote read after our trades
already shows them, so only later trades count; pending plans always count. Without this, ships planning from the
same cache herd onto one route, and a ship returns to a route it has just emptied.
"""
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from typing import Any, Iterable

from actors.trade.quotes import Quote

_TRADES = {"PURCHASE": 1, "SELL": -1}


@dataclass(frozen=True)
class Flow:
    """Units of a good moved at a market by us: + bought, - sold; `at` None for a plan not carried out yet."""
    market: str
    good: str
    units: int
    at: datetime | None = None


def ledger_flows(reader: Any, since: datetime) -> list[Flow]:
    """Our market transactions since `since`, from a CacheReader's ledger ([] without one)."""
    if reader is None or not hasattr(reader, "ledger"):
        return []
    return [Flow(e.waypoint, e.good, _TRADES[e.kind] * e.units, e.at) for e in reader.ledger(since, limit=None)
            if e.kind in _TRADES and e.waypoint and e.good]


def pending_flows(states: Iterable[Any], own_id: str) -> list[Flow]:
    """What the other running trade actors' and route traders' plans will still buy and sell."""
    flows = []
    for state in states:
        if hasattr(state, "route_flows") and state.actor_id != own_id and not state.finished:
            flows += state.route_flows()  # trading along a trip (actors/along)
        plan = getattr(state, "plan", None)
        if getattr(state, "kind", None) != "trade" or state.actor_id == own_id or plan is None or state.finished:
            continue
        held = state.cargo.get(plan.good, 0)
        to_buy = 0 if state.selling else max(0, state.target_units - held)
        flows += [Flow(plan.buy_market, plan.good, to_buy), Flow(plan.sell_market, plan.good, -(held + to_buy))]
    return [f for f in flows if f.units]


def adjusted(quotes: Iterable[Quote], flows: Iterable[Flow], price_step: float) -> list[Quote]:
    """`quotes` with the prices the flows after each quote's reading leave."""
    by_key: dict[tuple[str, str], list[Flow]] = {}
    for flow in flows:
        by_key.setdefault((flow.market, flow.good), []).append(flow)
    return [_moved(q, by_key.get((q.market, q.good), []), price_step) for q in quotes]


def _moved(q: Quote, flows: list[Flow], price_step: float) -> Quote:
    net = sum(f.units for f in flows if f.at is None or f.at > q.at)
    if not net or q.trade_volume <= 0:
        return q
    step = Fraction(str(price_step))
    factor = float((1 + step) if net > 0 else (1 - step)) ** (abs(net) / q.trade_volume)
    return q.model_copy(update={"purchase_price": round(q.purchase_price * factor),
                                "sell_price": round(q.sell_price * factor)})
