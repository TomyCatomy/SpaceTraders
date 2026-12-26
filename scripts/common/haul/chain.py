"""Choosing a purchase by the `chain` trades it starts: each first leg is continued, leg by leg, with the best trade
from where the last one ends, and judged by what the whole chain makes a second. Only the first leg is started; the
next one is planned afresh. A follow-on uses no (system, good, side) the chain has used, and is priced like any leg,
at the time the ship gets there."""
from scripts.common.haul.model import Leg, Quote, Ship, system_of

Trade = tuple[str, str, list[tuple[Quote, Quote]]]  # buy market, sell market, goods
KEPT, SINKS = 12, 3  # trades remembered per buy system; buyers looked at per source and good


class Chain:
    def __init__(self, planner):
        self.planner, self.universe, self.cfg = planner, planner.universe, planner.cfg
        self._sources: dict[str, list[Quote]] = {}  # system -> what is sold there
        for quotes in planner.buys.values():
            for q in quotes:
                self._sources.setdefault(system_of(q.market), []).append(q)
        self._dear = {g: sorted(v, key=lambda q: -q.sell) for g, v in planner.sales.items()}
        self._pools: dict[str, list[Trade]] = {}

    def rank(self, ship: Ship, legs: list[Leg], funds: float) -> list[Leg]:
        """Of the best `legs` (by score and by profit), those whose chain clears the minimum, best chain first."""
        beam = legs[:self.cfg.chain_beam]
        beam += [leg for leg in sorted(legs, key=lambda g: -g.profit)[:4] if leg not in beam]
        valued = [(self._value(ship, leg, funds), leg) for leg in beam]
        return [leg for value, leg in sorted((v for v in valued if v[0] is not None), key=lambda v: -v[0])]

    def legs(self, ship: Ship, first: Leg, funds: float) -> list[Leg]:
        """`first` and up to `chain - 1` legs after it."""
        found, used, at = [first], set(), self.planner.now
        while len(found) < self.cfg.chain:
            last = found[-1]
            at += last.seconds
            used |= {(system_of(f.market), f.good, f.side) for f in last.flows}
            here = Ship(ship.symbol, last.sell, ship.capacity, ship.speed)
            if (leg := self._follow(here, at, used, funds)) is None:
                break
            found.append(leg)
        return found

    def _value(self, ship: Ship, first: Leg, funds: float) -> float | None:
        legs = self.legs(ship, first, funds)
        profit = sum(leg.profit for leg in legs)
        if profit < self.cfg.chain_min_profit:
            return None
        # A chain that runs out of trades leaves the ship idle for the rest.
        seconds = sum(leg.seconds for leg in legs) + self.cfg.chain_gap * (self.cfg.chain - len(legs))
        return (profit - self.cfg.request_cost * sum(leg.requests for leg in legs)) / seconds

    def _follow(self, ship: Ship, at: float, used: set, funds: float) -> Leg | None:
        """The best unused trade bought within `chain_reach` jumps of `ship`."""
        here = system_of(ship.waypoint)
        self.universe.path(here, here, self.cfg.chain_reach)
        near = self.universe._paths[here, self.cfg.chain_reach]
        ranked = []
        for system in near:
            for buy, sell, goods in self._pool(system, ship.capacity):
                free = [(b, s) for b, s in goods if (system_of(buy), b.good, "B") not in used
                        and (system_of(sell), b.good, "S") not in used]
                out = free and self.universe.travel(ship.waypoint, buy, ship.speed, self.cfg)
                way = out and self.universe.travel(buy, sell, ship.speed, self.cfg)
                if way:
                    rate = _bound(free, ship.capacity) / (out[0] + way[0] + self.cfg.overhead)
                    ranked.append((rate, buy, sell, free))
        ranked.sort(key=lambda r: -r[0])
        priced = (self.planner.leg(ship, b, s, goods, funds, at) for _, b, s, goods in ranked[:self.cfg.chain_follow])
        return max((leg for leg in priced if leg), key=lambda leg: leg.score, default=None)

    def _pool(self, system: str, capacity: int) -> list[Trade]:
        """The most promising trades bought in `system`."""
        if system not in self._pools:
            found: dict[tuple[str, str], list[tuple[Quote, Quote]]] = {}
            for b in self._sources.get(system, []):
                for s in self._buyers(b):
                    found.setdefault((b.market, s.market), []).append((b, s))
            best = sorted(found.items(), key=lambda kv: -_bound(kv[1], capacity))[:KEPT]
            self._pools[system] = [(buy, sell, goods) for (buy, sell), goods in best]
        return self._pools[system]

    def _buyers(self, b: Quote) -> list[Quote]:
        planner, taken = self.planner, self.planner.claimed
        if (system_of(b.market), b.good, "B") in taken:
            return []
        found = []
        for s in self._dear.get(b.good, []):
            if s.sell < b.buy * (1 + self.cfg.min_margin) or len(found) == SINKS:
                break
            if s.market != b.market and (system_of(s.market), s.good, "S") not in taken and (
                    self.universe.reaches(b.market, s.market, planner.cfg)):
                found.append(s)
        return found


def _bound(goods: list[tuple[Quote, Quote]], capacity: int) -> float:
    """What the pair could make at most, roughly."""
    return sum((s.sell - b.buy) * min(capacity, b.volume * 3, s.volume * 4) for b, s in goods)
