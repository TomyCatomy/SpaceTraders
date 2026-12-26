"""Filling a hold for one (buy market, sell market) pair, tranche by tranche, best margin first."""
from dataclasses import dataclass

from scripts.common.haul.impact import Impact
from scripts.common.haul.model import Lot, Quote


@dataclass
class _Side:
    quote: Quote
    price: float  # of the next tranche
    step: float
    left: int = 0
    batches: int = 0

    def open(self) -> None:
        if self.left == 0:
            self.price *= 1 + self.step if self.batches else 1
            self.left, self.batches = self.quote.volume, self.batches + 1


def fill(pairs: list[tuple[Quote, Quote]], impact: Impact, buy_at: float, sell_at: float, room: int,
         funds: float) -> list[Lot]:
    """`pairs`: per good, its quote at the buy market and at the sell market."""
    cfg = impact.cfg
    sides = [(_Side(b, impact.buy_price(b, buy_at), impact.step("B", b.volume)),
              _Side(s, impact.sell_price(s, sell_at), -impact.step("S", s.volume))) for b, s in pairs]
    taken: dict[int, list[float]] = {}  # pair -> [units, cost, revenue, last price]
    while room > 0:
        best = _best(sides, cfg.min_margin, cfg.max_batches, funds)
        if best is None:
            break
        i, buy, sell = best
        buy.open(), sell.open()
        units = min(buy.left, sell.left, room, int(funds // buy.price))
        room, funds = room - units, funds - units * buy.price
        buy.left, sell.left = buy.left - units, sell.left - units
        row = taken.setdefault(i, [0, 0.0, 0.0, 0.0])
        row[0], row[1], row[2], row[3] = (row[0] + units, row[1] + units * buy.price, row[2] + units * sell.price,
                                          buy.price)
    return [Lot(sides[i][0].quote.good, int(u), round(cost), round(revenue), int(last * cfg.ceiling),
                sides[i][0].batches + sides[i][1].batches) for i, (u, cost, revenue, last) in taken.items()]


def _best(sides, min_margin: float, max_batches: int, funds: float):
    """The pair whose next tranche earns most a unit, if it still clears `min_margin`."""
    best, earns = None, 0.0
    for i, (buy, sell) in enumerate(sides):
        if (buy.left == 0 and buy.batches >= max_batches) or (sell.left == 0 and sell.batches >= max_batches):
            continue
        cost = buy.price if buy.left or not buy.batches else buy.price * (1 + buy.step)
        got = sell.price if sell.left or not sell.batches else sell.price * (1 + sell.step)
        if got >= cost * (1 + min_margin) and got - cost > earns and funds >= cost:
            best, earns = (i, buy, sell), got - cost
    return best
