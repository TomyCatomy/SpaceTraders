"""
What the lookahead search trades over: each system's best routes, priced from the cache once per planning and only for
the systems the search reaches.

A system's routes buy in it and sell there or within `max_jumps` of it, priced without the flight to the buy market
(`leg` adds it for wherever the ship then is). Sale prices outside `here`, the ship's real system, count
`jump_margin` less, in later legs too.
"""
import math
from typing import Any, Callable

from actors.jump import cached_links, system_of
from actors.trade.legs import _leg_options
from actors.trade.plan import TradePlan, plan_trades
from actors.trade.quotes import Quote, fuel_price_of
from actors.trade.systems import discounted, sell_only, trade_coords, trade_reach

KEPT = 24  # routes kept per system, best first ...
KEPT_PER_DESTINATION = 2  # ... plus this many to each system it sells in


class Universe:
    def __init__(self, reader: Any, here: str, known: Callable[[str], list[Quote]], own_coords: dict,
                 margin: float, max_jumps: int, cooldown: int | None, **pricing: Any):
        self.reader, self.here, self.known, self.margin = _Once(reader), here, known, margin
        self.max_jumps, self.cooldown, self.pricing = max_jumps, cooldown, pricing
        self.coords, self.fuel_price = dict(own_coords), fuel_price_of(known(here))
        self._links, self._quotes, self._routes, self._placed = {}, {}, {}, set()

    def links_of(self, reader: Any, system: str, cooldown: int | None) -> list:
        if system not in self._links:
            self._links[system] = cached_links(reader, system, cooldown)
        return self._links[system]

    def quotes(self, system: str) -> list[Quote]:
        if system not in self._quotes:
            found = self.known(system)
            self._quotes[system] = found if system == self.here else discounted(found, self.margin)
        return self._quotes[system]

    def routes(self, system: str) -> list[TradePlan]:
        if system not in self._routes:
            self._routes[system] = _kept(self._price(system))
        return self._routes[system]

    def _price(self, system: str) -> list[TradePlan]:
        reach = trade_reach(self.reader, system, True, self.max_jumps, self.cooldown, self.links_of)
        systems = reach.systems(system)
        for other in [s for s in systems if s not in self._placed]:
            self.coords.update(trade_coords(self.reader, [other], {}))
            self._placed.add(other)
        quotes = [q for other in systems for q in self.quotes(other)]
        return reach.routed(plan_trades(sell_only(quotes, system, 0), self.coords, "", jumps=reach.links or None,
                                        fuel_price=self.fuel_price, **self.pricing))

    def leg(self, location: str, route: TradePlan) -> tuple[int, int, int, str] | None:
        """(profit, seconds, tank units of the first leg, its mode) of `route` flown from `location`, in the flight
        mode that pays best per second; None if it then misses `min_profit`."""
        options = _leg_options(self.coords, location, route.buy_market, self.pricing["speed"],
                               self.pricing["fuel_capacity"], self.pricing["burn"])
        gross = route.revenue - route.cost - route.jump_cost
        priced = [(gross - self._fuel_cost(fuel + route.leg_fuel[1]), route.seconds + seconds, fuel, mode)
                  for mode, fuel, seconds, _ in options]
        best = max(priced, key=lambda p: p[0] / p[1], default=None)
        return best if best is not None and best[0] >= self.pricing["min_profit"] else None

    def _fuel_cost(self, fuel: int) -> int:
        return math.ceil(fuel * self.fuel_price / 100)

    def plan(self, route: TradePlan, leg: tuple[int, int, int, str]) -> TradePlan:
        """`route` as flown with that first leg."""
        profit, seconds, fuel, mode = leg
        total = fuel + route.leg_fuel[1]
        return route.model_copy(update=dict(
            profit=profit, seconds=seconds, profit_per_hour=profit * 3600 / seconds, fuel=total,
            fuel_cost=self._fuel_cost(total), leg_fuel=(fuel, route.leg_fuel[1]), modes=(mode, route.modes[1])))


class _Once:
    """A CacheReader asked each question once per planning: every link reads its gates' waypoints, which is slow."""
    def __init__(self, reader: Any):
        self._reader, self._seen = reader, {}

    def __getattr__(self, name: str) -> Callable:
        method = getattr(self._reader, name)

        def once(*args, **kwargs):
            key = (name, args, tuple(sorted(kwargs.items())))
            if key not in self._seen:
                self._seen[key] = method(*args, **kwargs)
            return self._seen[key]

        return once


def _kept(plans: list[TradePlan]) -> list[TradePlan]:
    """The best routes, and the best few to each system (a way out of a poor one is rarely among the best)."""
    taken: dict[str, int] = {}
    kept = []
    for rank, plan in enumerate(plans):
        dest = system_of(plan.sell_market)
        taken[dest] = taken.get(dest, 0) + 1
        if rank < KEPT or taken[dest] <= KEPT_PER_DESTINATION:
            kept.append(plan)
    return kept
