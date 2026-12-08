"""
Where to extract (pure over a CacheReader): each good's net value per unit hauled from a site, and the sites ranked.

A good's net value at a site is the best known sell price in the system less what hauling one unit to that market
costs: a transport's round trip (CRUISE, `Hauler` speed) at `time_value` credits/s plus its fuel, shared over the
transport's hold. A good only listed (no price known) is worth LISTED_VALUE; one no market is known to buy is not in
the values (the extractor jettisons it). Mining sites are ranked by the expected value per extraction from their
valid surveys (`weighted_value`: deposit shares x net values, each survey weighted by its size), siphon sites by
their gases at equal shares (SIPHON_GOODS: no surveys of gas giants exist).
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from actors.extract import MINE, SIPHON, best_by_value, survey_value, weighted_value
from actors.routing import DEFAULT_FUEL_PRICE, FUEL_UNIT, distance, fuel_cost, travel_seconds
from actors.survey import SURVEYABLE_TYPES
from actors.trade import cached_coords, cached_quotes, fuel_price_of

HAUL_TIME_VALUE = 2.0  # credits/s of a transport's time: about 7k/h, what shuttles trading at home earned live
LISTED_VALUE = 0.01  # a good some market lists but no price is known: kept, never ranked high
SIPHON_GOODS = ("HYDROCARBON", "LIQUID_HYDROGEN", "LIQUID_NITROGEN")  # what gas giants yield (live)
SITE_TYPES = {MINE: SURVEYABLE_TYPES, SIPHON: {"GAS_GIANT"}}


@dataclass(frozen=True)
class Hauler:
    speed: int = 15
    capacity: int = 40


@dataclass(frozen=True)
class SiteRank:
    waypoint: str
    type: str
    mode: str
    x: int
    y: int
    surveys: int  # valid surveys (MINE)
    value_per_unit: float | None  # expected net value per unit extracted (None: not surveyed yet)
    value_per_extraction: float | None  # times `yield_units`
    best_survey_value: float | None = None
    values: dict[str, float] = field(default_factory=dict)  # good -> net value per unit hauled from here


def good_values(reader: Any, system: str, site: str, hauler: Hauler = Hauler(),
                time_value: float = HAUL_TIME_VALUE) -> dict[str, float]:
    """good -> the best net value per unit hauled from `site` (see the module docstring)."""
    coords, quotes = cached_coords(reader, system), cached_quotes(reader, system, since=None)
    fuel_price = fuel_price_of(quotes) if quotes else DEFAULT_FUEL_PRICE
    values: dict[str, float] = {}
    for q in quotes:
        if q.sell_price > 0 and q.market in coords and site in coords:
            cost = _haul_cost(distance(coords[site], coords[q.market]), hauler, time_value, fuel_price)
            values[q.good] = max(values.get(q.good, float("-inf")), q.sell_price - cost)
    return values


def keep_values(values: dict[str, float], reader: Any, system: str, goods: list[str]) -> dict[str, float]:
    """`values` floored at LISTED_VALUE (a good any market buys is kept, whatever hauling costs), plus `goods`
    that a market only lists."""
    out = {g: max(v, LISTED_VALUE) for g, v in values.items()}
    for good in goods:
        if good not in out and reader.markets_trading(good, system=system):
            out[good] = LISTED_VALUE
    return out


def _haul_cost(d: float, hauler: Hauler, time_value: float, fuel_price: float) -> float:
    seconds = 2 * travel_seconds(d, max(1, hauler.speed)) if d > 0 else 0
    return (seconds * time_value + 2 * fuel_cost(d) * fuel_price / FUEL_UNIT) / max(1, hauler.capacity)


def rank_sites(reader: Any, system: str, now: datetime, mode: str = MINE, hauler: Hauler = Hauler(),
               yield_units: int = 10, time_value: float = HAUL_TIME_VALUE) -> list[SiteRank]:
    """The cached waypoints of `system` where `mode` extracts, best first; unsurveyed asteroids last."""
    cached = reader.waypoints(system)
    sites = [w for w in (cached.value if cached else []) if w.type in SITE_TYPES[mode]]
    ranks = [_rank(reader, system, w, now, mode, hauler, yield_units, time_value) for w in sites]
    return sorted(ranks, key=lambda r: (r.value_per_unit is None, -(r.value_per_unit or 0), r.waypoint))


def _rank(reader: Any, system: str, w: Any, now: datetime, mode: str, hauler: Hauler, yield_units: int,
          time_value: float) -> SiteRank:
    values = good_values(reader, system, w.symbol, hauler, time_value)
    if mode == SIPHON:
        unit, views, best = survey_value(list(SIPHON_GOODS), values), [], None
    else:
        views = reader.surveys(waypoint=w.symbol, valid_at=now)
        best_view = best_by_value(views, values)
        unit = weighted_value(views, values) if views else None
        best = None if best_view is None else survey_value(best_view.deposits, values)
    found = set(SIPHON_GOODS) if mode == SIPHON else {d for v in views for d in v.deposits}
    return SiteRank(w.symbol, w.type, mode, w.x, w.y, len(views), _round(unit),
                    _round(None if unit is None else unit * yield_units), _round(best),
                    {g: round(v, 2) for g, v in values.items() if g in found})


def _round(x: float | None) -> float | None:
    return None if x is None else round(x, 2)
