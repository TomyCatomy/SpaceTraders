"""The greedy plan of what to buy and sell at the stops ahead (pure)."""
import math
from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction

from actors.trade import MAX_BATCHES, PRICE_STEP, Quote, trade_units
from actors.trade.quotes import BUYABLE

PRICE_MAX_AGE = timedelta(minutes=30)  # prices older than this make no deal


@dataclass(frozen=True)
class Deal:
    """One transaction's worth: buy `units` of `good` at stop `start`, sell them at stop `end`."""
    good: str
    start: int
    end: int
    units: int
    cost: int
    revenue: int

    @property
    def profit(self) -> int:
        return self.revenue - self.cost


def plan_deals(quotes: dict[tuple[str, str], Quote], stops: list[str], room: list[int], exclude: set[str] = frozenset(),
               closed: set[str] = frozenset(), bought: dict[str, int] | None = None,
               sold: dict[tuple[str, str], int] | None = None, price_step: float = PRICE_STEP,
               max_batches: int = MAX_BATCHES) -> list[Deal]:
    """The better of two greedy runs: ranked by profit per unit, and by profit per unit per leg. `exclude`: goods not
    to trade; `closed`: stops to trade nothing at; `bought`: units already bought at the first stop, by good; `sold`:
    units already due for sale, by (market, good)."""
    pairs = list(_pairs(quotes, stops, exclude | {"FUEL"}, closed))
    state = dict(pairs=pairs, quotes=quotes, stops=stops, bought=bought or {}, sold=sold or {},
                 step=price_step, batches=max_batches)
    runs = [_Greedy(**state).run(list(room), per_leg) for per_leg in (False, True)]
    return max(runs, key=lambda deals: sum(d.profit for d in deals))


def _pairs(quotes, stops, exclude, closed):
    for (market, good), quote in quotes.items():
        if good in exclude or market in closed or quote.listing not in BUYABLE or market not in stops:
            continue
        start = stops.index(market)
        for end in range(start + 1, len(stops)):
            if stops[end] != market and stops[end] not in closed and (stops[end], good) in quotes:
                yield good, start, end


class _Greedy:
    def __init__(self, pairs, quotes, stops, bought, sold, step, batches):
        self.pairs, self.quotes, self.stops, self.step, self.batches = pairs, quotes, stops, step, batches
        self.bought = {(stops[0], good): units for good, units in bought.items()}
        self.sold = dict(sold)

    def run(self, room: list[int], per_leg: bool) -> list[Deal]:
        deals = []
        while best := self._best(room, per_leg):
            deals.append(best)
            buy, sell = (self.stops[best.start], best.good), (self.stops[best.end], best.good)
            self.bought[buy] = self.bought.get(buy, 0) + best.units
            self.sold[sell] = self.sold.get(sell, 0) + best.units
            for leg in range(best.start, best.end):
                room[leg] -= best.units
        return deals

    def _best(self, room: list[int], per_leg: bool) -> Deal | None:
        found = [d for pair in self.pairs if (d := self._deal(room, *pair))]
        return max(found, key=lambda d: d.profit / d.units / (d.end - d.start if per_leg else 1), default=None)

    def _deal(self, room: list[int], good: str, start: int, end: int) -> Deal | None:
        buy_key, sell_key = (self.stops[start], good), (self.stops[end], good)
        buy, sell = self.quotes[buy_key], self.quotes[sell_key]
        bought, sold = self.bought.get(buy_key, 0), self.sold.get(sell_key, 0)
        free = min(min(room[start:end]), *_tranche(buy.trade_volume, bought, self.batches),
                   *_tranche(sell.trade_volume, sold, self.batches))
        if free <= 0:
            return None
        rate = Fraction(str(self.step))
        pay = math.ceil(buy.purchase_price * (1 + rate * (bought // buy.trade_volume)))
        get = math.floor(sell.sell_price * (1 - rate * (sold // sell.trade_volume)))
        units, cost, revenue = trade_units(pay, buy.trade_volume, get, sell.trade_volume, free, math.inf, 1,
                                           self.step)
        return Deal(good, start, end, units, cost, revenue) if units and revenue > cost else None


def _tranche(volume: int, done: int, batches: int) -> tuple[int, int]:
    """What is left of the current transaction, and of the most transactions a market side takes."""
    return volume - done % volume, volume * batches - done
