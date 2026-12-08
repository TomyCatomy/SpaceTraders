"""The pure planner: the best good/buy/sell route from quotes."""
import math
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from typing import Iterable, Iterator, Mapping

from pydantic import BaseModel

from actors.routing import DEFAULT_FUEL_PRICE
from actors.trade.legs import Leg, round_options
from actors.trade.quotes import BUYABLE, MAX_BATCHES, PRICE_STEP, ROUND_OVERHEAD_SECONDS, Quote, fuel_price_of


class TradePlan(BaseModel):
    good: str
    buy_market: str
    sell_market: str
    units: int  # to buy (on top of what the ship already holds)
    buy_price: int  # first transaction's price per unit, as known
    sell_price: int
    buy_volume: int
    sell_volume: int
    cost: int  # estimated, price drift included
    revenue: int
    fuel: int  # tank units both trips burn
    fuel_cost: int  # credits
    seconds: int  # both trips plus ROUND_OVERHEAD_SECONDS
    profit: int  # revenue - cost - fuel_cost
    profit_per_hour: float
    modes: tuple[str, str] = ("CRUISE", "CRUISE")  # flight modes priced for start -> buy and buy -> sell
    fuel_price: int = DEFAULT_FUEL_PRICE  # credits per FUEL unit the plan priced fuel at


def trade_units(buy_price: int, buy_volume: int, sell_price: int, sell_volume: int, cap: int, budget: float,
                max_batches: int = MAX_BATCHES, price_step: float = PRICE_STEP) -> tuple[int, int, int]:
    """
    (units, cost, revenue) of the most units worth trading, unit by unit while the next one still earns something:
    the k-th transaction of `buy_volume` units costs `ceil(buy_price * (1 + price_step * k))` per unit and the k-th
    of `sell_volume` units pays `floor(sell_price * (1 - price_step * k))`. At most `cap` units (free hold), at most
    `max_batches` transactions per side, and a total cost within `budget`.
    """
    step = Fraction(str(price_step))
    cap = min(cap, max_batches * buy_volume, max_batches * sell_volume)
    units = cost = revenue = 0
    while units < cap:
        pay = math.ceil(buy_price * (1 + step * (units // buy_volume)))
        get = math.floor(sell_price * (1 - step * (units // sell_volume)))
        if get <= pay or cost + pay > budget:
            break
        units, cost, revenue = units + 1, cost + pay, revenue + get
    return units, cost, revenue


def plan_trades(quotes: Iterable[Quote], coords: Mapping[str, tuple[int, int]], start: str, *, free_cargo: int,
                credits: int | None, speed: int, fuel_capacity: int, credit_reserve: int = 0, min_profit: int = 0,
                since: datetime | None = None, fuel_price: int | None = None, max_batches: int = MAX_BATCHES,
                price_step: float = PRICE_STEP, burn: bool = False) -> list[TradePlan]:
    """
    Every profitable trade route for a ship at `start`, best first (profit per hour, then profit).

    Model and assumptions:
    - Prices: quotes seen at or after `since`; one per (market, good) (use `merge_quotes`). A good is bought where it
      is an EXPORT or EXCHANGE, and sold anywhere it is listed.
    - Units: at most `free_cargo`, at most `max_batches` transactions of `tradeVolume` on each side, and what the
      credits above `credit_reserve` buy after paying for fuel (`credits` None: no limit). Prices move as we trade:
      each transaction of `tradeVolume` units is assumed to move the price by `price_step` against us (purchase price
      up, sell price down; `trade_units`), and units are added only while the next one still earns something. This
      is deliberately conservative: real markets move by supply and activity, often less within a few transactions.
    - Flights: the direct flights start -> buy -> sell, each in CRUISE or, with `burn`, in BURN where a BURN hop fits
      the tank (actors/routing/ formulas); of the (up to four) mode pairs the one with the best profit per hour
      (then profit; CRUISE on ties) is the plan's (`modes`). Fuel stops are not priced: a route with them burns about
      as much, a little slower. The return trip is not counted: the next round starts where this one ends. A `start`
      without coordinates counts as the buy market (first leg free).
    - Fuel: what those flights burn, at `fuel_price` per 100 tank units (default: the cheapest known FUEL price).
    - Time: the flight seconds of those two legs plus ROUND_OVERHEAD_SECONDS.
    - Only routes with `profit >= min_profit` (and at least one unit) are returned.
    """
    quotes = [q for q in quotes if since is None or q.at >= since]
    by_good: dict[str, list[Quote]] = {}
    for q in quotes:
        by_good.setdefault(q.good, []).append(q)
    pricer = _RoutePricer(coords, start, free_cargo, math.inf if credits is None else credits - credit_reserve, speed,
                          fuel_capacity, fuel_price_of(quotes) if fuel_price is None else fuel_price, min_profit,
                          max_batches, price_step, burn)
    plans = [p for good, offers in sorted(by_good.items()) for p in pricer.routes(good, offers)]
    plans.sort(key=lambda p: (-p.profit_per_hour, -p.profit, p.good, p.buy_market, p.sell_market))
    return plans


@dataclass(frozen=True)
class _RoutePricer:
    """`plan_trades`' parameters, pricing one buy/sell pair at a time."""
    coords: Mapping[str, tuple[int, int]]
    start: str
    free_cargo: int
    funds: float  # credits above the reserve
    speed: int
    fuel_capacity: int
    fuel_price: int
    min_profit: int
    max_batches: int
    price_step: float
    burn: bool

    def routes(self, good: str, offers: list[Quote]) -> Iterator[TradePlan]:
        for buy in offers:
            if buy.listing in BUYABLE and buy.market in self.coords:
                plans = (self.route(good, buy, sell) for sell in offers if self.sells_higher(buy, sell))
                yield from (p for p in plans if p is not None)

    def sells_higher(self, buy: Quote, sell: Quote) -> bool:
        return sell.market != buy.market and sell.market in self.coords and sell.sell_price > buy.purchase_price

    def route(self, good: str, buy: Quote, sell: Quote) -> TradePlan | None:
        """The best plan (per hour) of buying `good` at `buy` and selling at `sell` over the flight modes; None if
        none clears `min_profit`."""
        options = round_options(self.coords, self.start, buy.market, sell.market, self.speed, self.fuel_capacity,
                                self.burn)
        plans = [p for p in (self.priced(good, buy, sell, legs) for legs in options) if p is not None]
        return max(plans, key=lambda p: (p.profit_per_hour, p.profit), default=None)  # the first (CRUISE) on ties

    def priced(self, good: str, buy: Quote, sell: Quote, legs: tuple[Leg, Leg]) -> TradePlan | None:
        fuel = legs[0][1] + legs[1][1]
        fuel_credits = math.ceil(fuel * self.fuel_price / 100)
        units, cost, revenue = trade_units(buy.purchase_price, buy.trade_volume, sell.sell_price, sell.trade_volume,
                                           self.free_cargo, self.funds - fuel_credits, self.max_batches,
                                           self.price_step)
        if units <= 0 or revenue - cost - fuel_credits < self.min_profit:
            return None
        return _trade_plan(good, buy, sell, (units, cost, revenue), fuel, fuel_credits,
                           legs[0][2] + legs[1][2] + ROUND_OVERHEAD_SECONDS, (legs[0][0], legs[1][0]),
                           self.fuel_price)


def _trade_plan(good: str, buy: Quote, sell: Quote, deal: tuple[int, int, int], fuel: int, fuel_credits: int,
                seconds: int, modes: tuple[str, str], fuel_price: int) -> TradePlan:
    units, cost, revenue = deal
    profit = revenue - cost - fuel_credits
    return TradePlan(good=good, buy_market=buy.market, sell_market=sell.market, units=units,
                     buy_price=buy.purchase_price, sell_price=sell.sell_price, buy_volume=buy.trade_volume,
                     sell_volume=sell.trade_volume, cost=cost, revenue=revenue, fuel=fuel, fuel_cost=fuel_credits,
                     seconds=seconds, profit=profit, profit_per_hour=profit * 3600 / seconds, modes=modes,
                     fuel_price=fuel_price)
