"""Ranking legs: purchases by what (buy, sell) pairs earn per hour and per request, sales of cargo aboard alike."""
from dataclasses import replace

from scripts.common.haul.age import discount
from scripts.common.haul.chain import Chain
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.deal import fill
from scripts.common.haul.impact import Impact
from scripts.common.haul.model import BUYS_FROM, SELLS_TO, Flow, Leg, Lot, Quote, Ship, system_of
from scripts.common.haul.pairs import by_good, pairs
from scripts.common.haul.penalty import Penalty, weighted_age
from scripts.common.haul.route import Router
from scripts.common.haul.universe import Universe

BEST_PAIRS, SELL_MARKETS = 400, 80


class Planner:
    def __init__(self, universe: Universe, impact: Impact, cfg: HaulConfig, now: float,
                 claimed: frozenset = frozenset(), without: frozenset = frozenset(), penalty: Penalty | None = None):
        self.penalty = penalty
        self.universe, self.impact, self.cfg, self.now = universe, impact, cfg, now
        self.claimed = claimed  # (system, good, side) other legs have (claims.py)
        self.far = replace(cfg, max_jumps=max(cfg.max_jumps, cfg.widen_jumps))  # the reach of a widened leg
        self.without = without  # goods not to buy: some are aboard, at their own cost
        self.buys = {g: v for g, v in by_good(universe, now - cfg.price_age, BUYS_FROM).items() if g not in without}
        self.sales = by_good(universe, now - cfg.price_age, SELLS_TO)
        self.floor = cfg.min_profit if cfg.chain <= 1 else 1  # a chain's minimum is over its legs together
        self.reachable = 0  # pairs the last ship of `purchases` could fly, before the cut to BEST_PAIRS

    def purchases(self, ship: Ship, funds: float, avoid: set[tuple[str, str]] = frozenset()) -> list[Leg]:
        """Every worthwhile purchase leg for an empty ship, best first; from farther when nothing near pays well."""
        legs = self._purchases(ship, funds, avoid)
        if self.cfg.chain > 1:
            legs = Chain(self).rank(ship, legs, funds)
        if self.far.max_jumps == self.cfg.max_jumps or legs and legs[0].score >= self.cfg.widen_score:
            return legs
        far = replace(self.far, widen_jumps=0)
        wide = Planner(self.universe, self.impact, far, self.now, self.claimed, self.without, self.penalty)
        found = wide._purchases(ship, funds, avoid)
        if self.cfg.chain > 1:  # the chain's minimum holds for widened legs too
            found = Chain(wide).rank(ship, found, funds)
        self.reachable = wide.reachable
        return found

    def _purchases(self, ship: Ship, funds: float, avoid: set[tuple[str, str]]) -> list[Leg]:
        flown = pairs(self.buys, self.sales, self.cfg, ship.waypoint, self._reaches, ship.capacity, self.claimed)
        self.reachable, found = len(flown), []
        for (buy, sell), goods in flown[:BEST_PAIRS]:
            if (buy, sell) not in avoid and (leg := self.leg(ship, buy, sell, goods, funds)):
                found.append(leg)
        found.sort(key=lambda leg: -leg.score)
        if self.cfg.max_stops > 2:
            router = Router(self)
            found[:self.cfg.stop_legs] = [router.extend(ship, leg, funds) for leg in found[:self.cfg.stop_legs]]
            found.sort(key=lambda leg: -leg.score)
        return found

    def _reaches(self, a: str, b: str) -> bool:
        return self.universe.reaches(a, b, self.cfg)

    def leg(self, ship: Ship, buy: str, sell: str, goods: list[tuple[Quote, Quote]], funds: float,
            start: float | None = None) -> Leg | None:
        """The leg of one buy and one sell market, begun at `start` (now); None: it does not pay."""
        out = self.universe.travel(ship.waypoint, buy, ship.speed, self.cfg)
        way = self.universe.travel(buy, sell, ship.speed, self.cfg)
        if out is None or way is None:
            return None
        buy_at = (self.now if start is None else start) + out[0]
        sell_at = buy_at + way[0] + self.cfg.overhead
        lots = fill(goods, self.impact, buy_at, sell_at, ship.capacity, min(funds, self.cfg.max_cost))
        if not lots:
            return None
        fare = self.universe.fare(ship.waypoint, out[1], self.cfg) + self.universe.fare(buy, way[1], self.cfg)
        profit = sum(lot.revenue - lot.cost for lot in lots) - fare
        ahead = 0.0 if start is None else start - self.now  # a follow-on is planned afresh when its turn comes
        read_at = {b.good: b.at for b, _ in goods}
        seconds = out[0] + way[0] + self.cfg.overhead
        short = self._short(lots, read_at, buy_at - ahead, profit, seconds)
        ranked = short is not None and self.cfg.penalty_rank
        off = short if ranked else discount(self.cfg, lots, read_at, buy_at - ahead)
        if profit - off < self.floor:
            return None
        flows = [Flow(buy, lot.good, "B", lot.units, buy_at) for lot in lots]
        flows += [Flow(sell, lot.good, "S", lot.units, sell_at) for lot in lots]
        jumps = len(out[1]) + len(way[1])
        requests = 10 + 6 * jumps + 2 * sum(lot.batches for lot in lots)
        return Leg(buy, sell, tuple(lots), out[1], way[1], profit, seconds, requests,
                   (profit - off - self.cfg.request_cost * requests) / seconds, tuple(flows), discount=off, short=short)

    def _short(self, lots: list[Lot], read_at: dict[str, float], arrive: float, profit: int,
               seconds: float) -> int | None:
        """What a leg like this is likely to fall short of `profit` (penalty.py)."""
        if self.penalty is None:
            return None
        age = weighted_age([(lot.cost, arrive - read_at[lot.good]) for lot in lots])
        return round(max(0, profit) * self.penalty.share(seconds, profit, age))

    def sales_of(self, ship: Ship, cargo: dict[str, int], avoid: set[str] = frozenset(),
                 least: dict[str, float] = {}) -> list[Leg]:
        """Where to sell what is aboard, best first: most revenue, less the ship's time and requests (no minimum:
        the goods are bought). No unit counts below its `least` price."""
        markets = sorted({q.market for good in cargo for q in self.dearest(good, ship.waypoint)} - set(avoid))
        found = [leg for market in markets if (leg := self.sale(ship, market, cargo, least))]
        return sorted(found, key=lambda leg: -leg.score)

    def dearest(self, good: str, start: str) -> list[Quote]:
        """The best payers of `good` in reach of `start` quoted within `price_age`; with none, however old."""
        quoted = (q for goods in self.universe.quotes.values() if (q := goods.get(good)))
        known = [q for q in quoted if self.universe.reaches(start, q.market, self.far)]
        offers = [q for q in known if q.at >= self.now - self.cfg.price_age] or known
        return sorted(offers, key=lambda q: -q.sell)[:SELL_MARKETS]

    def sale(self, ship: Ship, market: str, cargo: dict[str, int], least: dict[str, float] = {}) -> Leg | None:
        """Selling at `market` what fetches the `least` price there; None: nothing does, or not the jumps' cost."""
        way = self.universe.travel(ship.waypoint, market, ship.speed, self.far)
        if way is None:
            return None
        at, quotes = self.now + way[0], self.universe.quotes[market]
        lots, flows = [], []
        for good, units in sorted(cargo.items()):
            if (q := quotes.get(good)) is None:
                continue
            sold, got = self._sold(q, units, at, least.get(good, 0.0))
            if not sold:
                continue
            lots.append(Lot(good, sold, 0, round(got), 0, -(-sold // max(1, q.volume))))
            flows.append(Flow(market, good, "S", sold, at))
        revenue = sum(lot.revenue for lot in lots) - self.universe.fare(ship.waypoint, way[1], self.far)
        if not lots or revenue <= 0:
            return None
        seconds = way[0] + self.cfg.overhead
        requests = 6 + 6 * len(way[1]) + sum(lot.batches for lot in lots)
        # Not per second: that would always "sell" straight back where the goods were bought, at a loss.
        taken = sum(lot.revenue for lot in lots if (system_of(market), lot.good, "S") in self.claimed)
        worth = (revenue - taken * self.cfg.claim_penalty - self.cfg.ship_value * seconds
                 - self.cfg.request_cost * requests)
        return Leg(None, market, tuple(lots), (), way[1], round(revenue), seconds, requests, worth, tuple(flows))

    def _sold(self, q: Quote, units: int, at: float, least: float) -> tuple[int, float]:
        """(units, money) of `units` sold at `q`, a transaction at a time while the price holds `least`."""
        price, step, volume = self.impact.sell_price(q, at), self.impact.step("S", q.volume), max(1, q.volume)
        sold, got = 0, 0.0
        for i in range(0, units, volume):
            if (unit := price * (1 - step) ** (i // volume)) < least:
                break
            sold, got = sold + min(volume, units - i), got + min(volume, units - i) * unit
        return sold, got
