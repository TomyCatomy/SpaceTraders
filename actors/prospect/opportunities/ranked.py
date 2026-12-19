"""Every kind of opportunity in one ranked list (pure): trade routes, extraction sites, ship price spreads."""
from datetime import datetime
from typing import Iterable

from actors.prospect.opportunities.models import ExtractionProspect, Opportunity, ShipTypePrices, TradeProspect


def ranked(trade: Iterable[TradeProspect], extraction: Iterable[ExtractionProspect],
           ships: Iterable[ShipTypePrices], now: datetime, factor: float, limit: int,
           rank: str = "cycle") -> list[Opportunity]:
    """Rates first, best credits per hour first (trade routes; sites per drone, the better of hauled and sold on
    the spot); then the ship types whose dearest yard asks more than `factor` x the cheapest, by the saving of
    buying at the cheapest yard over the median one. Sites of unknown value are left out (GET /prospects/extraction
    lists them). The first `limit`. `rank` "first_cycle" (trade routes of a given ship): rates by the first
    cycle's rate, routes without one and sites after them."""
    rates = [_trade(t) for t in trade] + [_site(e) for e in extraction if e.best_credits_per_hour is not None]
    rates.sort(key=_first_cycle if rank == "first_cycle" else _rate)
    savings = [_ships(s, now) for s in ships if s.spread > factor]
    savings.sort(key=lambda o: -(o.credits_per_trip or 0))
    return (rates + savings)[:limit]


def _rate(o: Opportunity) -> float:
    return -(o.credits_per_hour or 0)


def _first_cycle(o: Opportunity) -> tuple[bool, float, float]:
    return o.first_cycle_per_hour is None, -(o.first_cycle_per_hour or 0), _rate(o)


def _trade(t: TradeProspect) -> Opportunity:
    p = t.plan
    return Opportunity(kind="trade", systems=sorted({t.buy_system, t.sell_system}),
                       ref=f"{p.good} {p.buy_market}->{p.sell_market}", description=t.description,
                       credits_per_hour=t.credits_per_hour, credits_per_trip=t.credits_per_trip,
                       trip_seconds=t.trip_seconds,
                       first_cycle_per_hour=t.first_cycle_per_hour, oldest_price_at=t.oldest_price_at,
                       data_age_seconds=t.data_age_seconds)


def _site(e: ExtractionProspect) -> Opportunity:
    return Opportunity(kind="extraction", systems=[e.system], ref=e.waypoint, description=e.description,
                       credits_per_hour=e.best_credits_per_hour, oldest_price_at=e.oldest_price_at,
                       data_age_seconds=e.data_age_seconds)


def _ships(s: ShipTypePrices, now: datetime) -> Opportunity:
    dearest = s.yards[-1]
    text = (f"{s.ship_type}: {s.cheapest.price} at {s.cheapest.shipyard}, median {round(s.median)}, up to "
            f"{dearest.price} at {dearest.shipyard} ({s.spread}x)")
    return Opportunity(kind="ships", systems=sorted({y.system for y in s.yards}), ref=s.ship_type, description=text,
                       credits_per_hour=None, credits_per_trip=round(s.median - s.cheapest.price),
                       oldest_price_at=s.oldest_price_at,
                       data_age_seconds=round((now - s.oldest_price_at).total_seconds(), 1))
