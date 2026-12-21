"""
The sale route (pure): which markets to visit, in which order, and which good to sell where, for the cargo aboard.

Every good aboard may go to any market known to buy it: one with a known sell price (a `Quote`, already moved by our
own trades, see actors/trade/impact.py), else one only known to list it (`listed`, priced at LISTED_PRICE so it is
still sold somewhere rather than carried around). A route is up to `max_stops` markets; each good goes to the
route's market where it earns most, its price falling by `price_step` per `tradeVolume` sold (our own impact within
the sale). Routes are valued at revenue - seconds x `time_value` - fuel burned x `fuel_price` / FUEL_UNIT, flown in
CRUISE from `start`; the best wins. Goods no market is known to buy are in `jettison`.
"""
from dataclasses import dataclass, field
from itertools import combinations, permutations

from actors.routing import FUEL_UNIT, distance, fuel_cost, travel_seconds
from actors.trade import Quote

LISTED_PRICE = 1  # what a good is valued at where a market lists it but no price is known
STOP_SECONDS = 5  # docking, the market read and the sales, per stop (as the trade planner's ROUND_OVERHEAD)
MAX_CANDIDATES = 6  # markets considered for a route: those that would earn most on their own


@dataclass(frozen=True)
class SalePlan:
    order: list[str] = field(default_factory=list)  # markets, in visiting order
    assign: dict[str, str] = field(default_factory=dict)  # good -> market
    revenue: int = 0
    seconds: int = 0
    fuel: int = 0  # tank units burned
    value: float = 0.0
    jettison: list[str] = field(default_factory=list)  # goods aboard no known market buys


def sale_revenue(units: int, price: int, volume: int, price_step: float) -> int:
    """Selling `units` in lots of `volume`, each lot `price_step` cheaper than the one before."""
    total, lot, factor = 0, 0, 1.0
    while units > 0:
        sold = min(units, max(1, volume))
        total += round(sold * price * factor)
        units, lot, factor = units - sold, lot + 1, factor * (1 - price_step)
    return total


def plan_sales(cargo: dict[str, int], start: str, quotes: list[Quote], listed: dict[str, list[str]],
               coords: dict[str, tuple[int, int]], speed: int, time_value: float = 0.0, fuel_price: float = 100,
               price_step: float = 0.05, max_stops: int = 3) -> SalePlan:
    """The best sale route for `cargo` (good -> units; FUEL and other kept goods already left out)."""
    earn = _earnings(cargo, quotes, listed, price_step)
    goods = sorted(g for g, n in cargo.items() if n > 0)
    jettison = [g for g in goods if not earn.get(g)]
    markets = _candidates(earn, coords)
    plans = [_route(order, earn, start, coords, speed, time_value, fuel_price)
             for k in range(1, min(max_stops, len(markets)) + 1)
             for subset in combinations(markets, k) for order in permutations(subset)]
    best = max(plans, key=lambda p: (p.value, -len(p.order)), default=SalePlan())
    return SalePlan(best.order, best.assign, best.revenue, best.seconds, best.fuel, best.value, jettison)


def _earnings(cargo: dict[str, int], quotes: list[Quote], listed: dict[str, list[str]],
              price_step: float) -> dict[str, dict[str, int]]:
    """good -> market -> what selling all of it there earns."""
    earn: dict[str, dict[str, int]] = {}
    for q in quotes:
        if cargo.get(q.good, 0) > 0 and q.sell_price > 0:
            earn.setdefault(q.good, {})[q.market] = sale_revenue(cargo[q.good], q.sell_price, q.trade_volume,
                                                                 price_step)
    for good, markets in listed.items():
        for market in markets:
            if cargo.get(good, 0) > 0:
                earn.setdefault(good, {}).setdefault(market, cargo[good] * LISTED_PRICE)
    return earn


def _candidates(earn: dict[str, dict[str, int]], coords: dict[str, tuple[int, int]]) -> list[str]:
    alone: dict[str, int] = {}
    for by_market in earn.values():
        for market, revenue in by_market.items():
            if market in coords:
                alone[market] = alone.get(market, 0) + revenue
    return sorted(alone, key=lambda m: (-alone[m], m))[:MAX_CANDIDATES]


def _route(order: tuple[str, ...], earn: dict[str, dict[str, int]], start: str, coords: dict[str, tuple[int, int]],
           speed: int, time_value: float, fuel_price: float) -> SalePlan:
    assign, revenue = {}, 0
    for good, by_market in earn.items():
        best = max((m for m in order if m in by_market), key=lambda m: by_market[m], default=None)
        if best is not None:
            assign[good], revenue = best, revenue + by_market[best]
    used = [m for m in order if m in assign.values()]
    seconds, fuel, here = 0, 0, coords.get(start)
    for market in used:
        d = 0.0 if here is None else distance(here, coords[market])
        seconds += (travel_seconds(d, max(1, speed)) if d > 0 else 0) + STOP_SECONDS
        fuel, here = fuel + (fuel_cost(d) if d > 0 else 0), coords[market]
    value = revenue - seconds * time_value - fuel * fuel_price / FUEL_UNIT
    return SalePlan(used, assign, revenue, seconds, fuel, value)
