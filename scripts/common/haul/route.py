"""Further stops in the buy and sell systems: the jumps are paid already and a hop inside a system takes about a
minute, so goods from (and for) a neighbour fill more of the hold. A leg takes up to `max_stops` markets."""
from collections.abc import Iterable
from dataclasses import replace

from scripts.common.haul.age import discount
from scripts.common.haul.deal import fill
from scripts.common.haul.model import Flow, Leg, Quote, Ship, system_of

Goods = dict[str, dict[str, Quote]]  # market -> good -> quote


def by_market(offers: dict[str, list[Quote]], side: str, claimed: frozenset) -> Goods:
    found: Goods = {}
    for good, quotes in offers.items():
        for q in quotes:
            if (system_of(q.market), good, side) not in claimed:
                found.setdefault(q.market, {})[good] = q
    return found


class Router:
    def __init__(self, planner):
        self.universe, self.impact, self.cfg, self.now = planner.universe, planner.impact, planner.cfg, planner.now
        self.floor = planner.floor
        self.sources = by_market(planner.buys, "B", planner.claimed)
        self.sinks = by_market(planner.sales, "S", planner.claimed)

    def extend(self, ship: Ship, leg: Leg, funds: float) -> Leg:
        """`leg` with the stops that raise its score, added a good's two ends at a time; else `leg` as it is."""
        buys, sells = [leg.buy], [leg.sell]
        best = start = self._price(ship, buys, sells, funds)
        near = self._near(system_of(leg.buy), system_of(leg.sell))
        while best is not None:
            tried = [(self._price(ship, *stops, funds), stops) for stops in self._with(buys, sells, near)]
            better = [(found, stops) for found, stops in tried if found and found.score > best.score]
            if not better:
                break
            best, (buys, sells) = max(better, key=lambda t: t[0].score)
        return leg if best is start else best

    def _near(self, source: str, sink: str) -> list[tuple[str, str]]:
        """(buy market, sell market) of the two systems that trade a good between them with the margin."""
        buyers: dict[str, list[Quote]] = {}
        for market, goods in self.sinks.items():
            if system_of(market) == sink and market in self.universe.coords:
                for good, q in goods.items():
                    buyers.setdefault(good, []).append(q)
        return sorted({(b.market, s.market) for market, goods in self.sources.items()
                       if system_of(market) == source and market in self.universe.coords
                       for good, b in goods.items() for s in buyers.get(good, [])
                       if s.market != market and s.sell >= b.buy * (1 + self.cfg.min_margin)})

    def _with(self, buys: list[str], sells: list[str], near: list) -> Iterable[tuple[list[str], list[str]]]:
        """The stops with one of `near` added, `max_stops` at most."""
        seen = set()
        for buy, sell in near:
            grown = (buys if buy in buys else [*buys, buy]), (sells if sell in sells else [*sells, sell])
            key = tuple(grown[0]), tuple(grown[1])
            if grown != (buys, sells) and len(grown[0]) + len(grown[1]) <= self.cfg.max_stops and key not in seen:
                seen.add(key)
                yield grown

    def _goods(self, buys: list[str], sells: list[str]) -> list[tuple[Quote, Quote]]:
        """Per good, the cheapest of the buy stops and the dearest of the sell stops, if the margin is enough."""
        cheap: dict[str, Quote] = {}
        for market in buys:
            for good, q in self.sources.get(market, {}).items():
                if good not in cheap or q.buy < cheap[good].buy:
                    cheap[good] = q
        found = []
        for good, b in cheap.items():
            offers = [q for m in sells if (q := self.sinks.get(m, {}).get(good)) and m != b.market]
            if offers and (s := max(offers, key=lambda q: q.sell)).sell >= b.buy * (1 + self.cfg.min_margin):
                found.append((b, s))
        return found

    def _order(self, stops: list[str], speed: int) -> tuple[list[str], float]:
        """`stops` of one system, nearest first after the first, and the time between them."""
        route, left, seconds = stops[:1], stops[1:], 0.0
        while left:
            here = route[-1]
            nxt = min(left, key=lambda m: (self.universe.flight(here, m, speed), m))
            seconds += self.universe.flight(here, nxt, speed) + self.cfg.stop_seconds
            route.append(nxt)
            left = [m for m in left if m != nxt]
        return route, seconds

    def _price(self, ship: Ship, buys: list[str], sells: list[str], funds: float) -> Leg | None:
        """The leg buying at `buys` in turn and selling at `sells`; None: no way, or a stop that trades nothing."""
        cfg, universe = self.cfg, self.universe
        buys, buy_hops = self._order(buys, ship.speed)
        sells, sell_hops = self._order(sells, ship.speed)
        out = universe.travel(ship.waypoint, buys[0], ship.speed, cfg)
        way = universe.travel(buys[-1], sells[0], ship.speed, cfg)
        if out is None or way is None:
            return None
        goods = self._goods(buys, sells)
        buy_at = self.now + out[0] + buy_hops
        sell_at = buy_at + way[0] + sell_hops + cfg.overhead
        lots = fill(goods, self.impact, buy_at, sell_at, ship.capacity, min(funds, cfg.max_cost))
        where = {b.good: (b.market, s.market) for b, s in goods}
        if any(set(stops) - {where[lot.good][i] for lot in lots} for i, stops in enumerate((buys, sells))):
            return None
        fare = universe.fare(ship.waypoint, out[1], cfg) + universe.fare(buys[-1], way[1], cfg)
        profit = sum(lot.revenue - lot.cost for lot in lots) - fare
        off = discount(cfg, lots, {b.good: b.at for b, _ in goods}, buy_at)
        if not lots or profit - off < self.floor:
            return None
        batches, jumps = sum(lot.batches for lot in lots), len(out[1]) + len(way[1])
        requests = 10 + 6 * jumps + 2 * batches + 4 * (len(buys) + len(sells) - 2)
        seconds = sell_at - self.now + cfg.trade_seconds * batches
        score = (profit - off - cfg.request_cost * requests) / seconds
        flows = [Flow(where[lot.good][0], lot.good, "B", lot.units, buy_at) for lot in lots]
        flows += [Flow(where[lot.good][1], lot.good, "S", lot.units, sell_at) for lot in lots]
        lots = tuple(replace(lot, market=where[lot.good][0]) for lot in lots)
        return Leg(buys[0], sells[0], lots, out[1], way[1], profit, seconds, requests, score, tuple(flows),
                   tuple(buys[1:]), off)
