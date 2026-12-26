"""The pure planner: the best good/buy/sell route from quotes."""
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Iterator, Mapping

from actors.jump import indexed
from actors.trade.deal import TradePlan, _trade_plan, trade_units
from actors.trade.legs import Leg, Links, round_options
from actors.trade.quotes import BUYABLE, MAX_BATCHES, PRICE_STEP, ROUND_OVERHEAD_SECONDS, Quote, fuel_price_of

__all__ = ["TradePlan", "plan_trades", "trade_units"]


def plan_trades(quotes: Iterable[Quote], coords: Mapping[str, tuple[int, int]], start: str, *, free_cargo: int,
                credits: int | None, speed: int, fuel_capacity: int, min_profit: int = 0,
                since: datetime | None = None, fuel_price: int | None = None, max_batches: int = MAX_BATCHES,
                price_step: float = PRICE_STEP, burn: bool = False, jumps: Links = None) -> list[TradePlan]:
    """
    Every profitable trade route for a ship at `start`, best first (profit per hour, then profit).

    Model and assumptions:
    - Prices: quotes seen at or after `since`; one per (market, good) (use `merge_quotes`). A good is bought where it
      is an EXPORT or EXCHANGE, and sold anywhere it is listed.
    - Units: at most `free_cargo`, at most `max_batches` transactions of `tradeVolume` on each side, and what the
      credits buy after paying for fuel (`credits` None: no limit). Prices move as we trade:
      each transaction of `tradeVolume` units is assumed to move the price by `price_step` against us (purchase price
      up, sell price down; `trade_units`), and units are added only while the next one still earns something. This
      is deliberately conservative: real markets move by supply and activity, often less within a few transactions.
    - Flights: the direct flights start -> buy -> sell, each in CRUISE or, with `burn`, in BURN where a BURN hop fits
      the tank (actors/routing/ formulas); of the (up to four) mode pairs the one with the best profit per hour
      (then profit; CRUISE on ties) is the plan's (`modes`). Fuel stops are not priced: a route with them burns about
      as much, a little slower. The return trip is not counted: the next round starts where this one ends. A `start`
      without coordinates counts as the buy market (first leg free).
    - Fuel: what those flights burn, at `fuel_price` per 100 tank units (default: the cheapest known FUEL price).
    - Jumps (`jumps`, actors/jump/ `JumpLink`s; default None: one system, as before): a leg between two systems
      flies to the link's gate, jumps (its ANTIMATTER credits, and its cooldown counted as time, so valued at the
      plan's profit per second) and flies on from the far gate; systems no direct link joins are not traded between.
    - Time: the flight seconds of those two legs (jump cooldowns included) plus ROUND_OVERHEAD_SECONDS.
    - Only routes with `profit >= min_profit` (and at least one unit) are returned.
    """
    quotes = [q for q in quotes if since is None or q.at >= since]
    by_good: dict[str, list[Quote]] = {}
    for q in quotes:
        by_good.setdefault(q.good, []).append(q)
    pricer = _RoutePricer(coords, start, free_cargo, math.inf if credits is None else credits, speed,
                          fuel_capacity, fuel_price_of(quotes) if fuel_price is None else fuel_price, min_profit,
                          max_batches, price_step, burn, None if jumps is None else indexed(jumps))
    plans = [p for good, offers in sorted(by_good.items()) for p in pricer.routes(good, offers)]
    plans.sort(key=lambda p: (-p.profit_per_hour, -p.profit, p.good, p.buy_market, p.sell_market))
    return plans


@dataclass(frozen=True)
class _RoutePricer:
    """`plan_trades`' parameters, pricing one buy/sell pair at a time."""
    coords: Mapping[str, tuple[int, int]]
    start: str
    free_cargo: int
    funds: float  # the credits it may spend
    speed: int
    fuel_capacity: int
    fuel_price: int
    min_profit: int
    max_batches: int
    price_step: float
    burn: bool
    links: Links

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
                                self.burn, self.links)
        plans = [p for p in (self.priced(good, buy, sell, legs) for legs in options) if p is not None]
        return max(plans, key=lambda p: (p.profit_per_hour, p.profit), default=None)  # the first (CRUISE) on ties

    def priced(self, good: str, buy: Quote, sell: Quote, legs: tuple[Leg, Leg]) -> TradePlan | None:
        fuel = legs[0][1] + legs[1][1]
        fuel_credits = math.ceil(fuel * self.fuel_price / 100)
        jumps = (legs[0][3], legs[1][3])
        units, cost, revenue = trade_units(buy.purchase_price, buy.trade_volume, sell.sell_price, sell.trade_volume,
                                           self.free_cargo, self.funds - fuel_credits - sum(jumps), self.max_batches,
                                           self.price_step)
        if units <= 0 or revenue - cost - fuel_credits - sum(jumps) < self.min_profit:
            return None
        return _trade_plan(good, buy, sell, (units, cost, revenue), fuel, fuel_credits,
                           legs[0][2] + legs[1][2] + ROUND_OVERHEAD_SECONDS, (legs[0][0], legs[1][0]),
                           self.fuel_price, jumps, (legs[0][1], legs[1][1]))
