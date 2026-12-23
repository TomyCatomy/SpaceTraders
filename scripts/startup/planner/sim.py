"""Simulate one setting forward in small time steps."""
import math

from scripts.startup.planner.assumptions import DT, HORIZON, SHUTTLE_UNITS
from scripts.startup.planner.fleet import Fleet
from scripts.startup.planner.market import Market
from scripts.startup.planner.model import Forecast, LeaderRule, Settings, Situation


class Simulation:
    def __init__(self, at: Situation, settings: Settings):
        self.ceilings = settings.ceilings
        self.fleet = Fleet(at, settings)
        self.markets = [Market(at.rates.markets[g], n, at.rates.feeding.get(g))
                        for g, n in at.needs.items() if n > 0]
        self.capacity = 0.0
        self.measured = at.rates.trade is not None
        self._note_buying()

    def _left(self) -> int:
        return sum(m.left for m in self.markets)

    def _ceiling(self, market: Market, most: int) -> float:
        rule = self.ceilings
        if isinstance(rule, LeaderRule):
            multiple = rule.lead if market.left >= most else rule.other
        else:
            multiple = rule[market.good]
        return math.ceil(multiple * market.resting)

    def _buy(self) -> None:
        """Lots while the buyers have room, the price is under the ceiling and the cash above the reserve; the
        material with most left first."""
        self.capacity += self.fleet.buyer_units()
        most = max(m.left for m in self.markets)
        caps = {m.good: self._ceiling(m, most) for m in self.markets}
        open_ = [m for m in self.markets if m.left]
        while open_:
            market = max(open_, key=lambda m: m.left)
            units, cost = market.next_lot()
            if units > self.capacity:
                break
            if market.price > caps[market.good] or not self.fleet.pay(cost):
                open_.remove(market)
                continue
            market.buy(units)
            self.capacity -= units
            if not market.left:
                open_.remove(market)
        self.capacity = min(self.capacity, max(m.lot for m in self.markets))  # idle time is not saved up
        self._note_buying()

    def _note_buying(self) -> None:
        """Whether any material is under its ceiling with the cash for a lot."""
        left = [m for m in self.markets if m.left]
        most = max((m.left for m in left), default=0)
        self.fleet.buying = any(self._affordable(m, self._ceiling(m, most)) for m in left)

    def _affordable(self, market: Market, cap: int) -> bool:
        return market.price <= cap and self.fleet.cash - self.fleet.reserve >= market.next_lot()[1]

    def _feed_and_recover(self) -> None:
        """Shuttles split over the materials that feeding helps (most left first); a losing feed needs the cash."""
        fed = sorted((m for m in self.markets if m.left and m.gain > 0), key=lambda m: -m.left)
        rates = {}
        for i, market in enumerate(fed):
            ships = self.fleet.shuttles // len(fed) + (i < self.fleet.shuttles % len(fed))
            units = ships * SHUTTLE_UNITS
            if units and self.fleet.pay(units * DT * market.input_cost):
                rates[market.good] = units
        for market in self.markets:
            market.recover(DT, rates.get(market.good, 0.0))

    def _result(self, hours: float | None, note: str = "") -> Forecast:
        return Forecast(hours, round(self.fleet.spend), round(self.fleet.lowest), self._left(), note)

    def _stuck(self) -> bool:
        """No income and not the cash for any lot: nothing will ever change."""
        cheapest = min(min(m.price, m.resting) * min(m.lot, m.left) for m in self.markets if m.left)
        return self.fleet.income() <= 0 and self.fleet.cash - self.fleet.reserve < cheapest

    def _no_income(self) -> str:
        if self.measured:
            return "out of cash with no income"
        return "not enough data yet: no trading income measured"

    def run(self, limit: float = HORIZON) -> Forecast:
        for tick in range(int(limit / DT + 1e-9)):
            if not self._left():
                return self._result(tick * DT)
            if self._stuck():
                return self._result(None, self._no_income())
            self.fleet.buy_ships()
            self._buy()
            self._feed_and_recover()
            self.fleet.earn()
        if not self._left():
            return self._result(int(limit / DT + 1e-9) * DT)
        return self._result(None, "not complete within the horizon")


def missing_markets(at: Situation) -> list[str]:
    return sorted(g for g, n in at.needs.items() if n > 0 and g not in at.rates.markets)


def forecast(at: Situation, settings: Settings, limit: float = HORIZON) -> Forecast:
    """What `settings` would do from here, given up after `limit` hours."""
    missing = missing_markets(at)
    if missing:
        left = sum(n for n in at.needs.values() if n > 0)
        return Forecast(None, 0, at.credits, left, f"no market rate for {', '.join(missing)}")
    return Simulation(at, settings).run(limit)
