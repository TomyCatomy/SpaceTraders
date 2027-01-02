"""A priced trade route (`TradePlan`) and how many units are worth trading (`trade_units`)."""
import math
from fractions import Fraction

from pydantic import BaseModel

from actors.routing import DEFAULT_FUEL_PRICE
from actors.trade.quotes import MAX_BATCHES, PRICE_STEP, Quote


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
    seconds: int  # both trips (jump cooldowns included) plus ROUND_OVERHEAD_SECONDS
    profit: int  # revenue - cost - fuel_cost - jump_cost
    profit_per_hour: float
    modes: tuple[str, str] = ("CRUISE", "CRUISE")  # flight modes priced for start -> buy and buy -> sell
    fuel_price: int = DEFAULT_FUEL_PRICE  # credits per FUEL unit the plan priced fuel at
    jump_costs: tuple[int, int] = (0, 0)  # ANTIMATTER credits of start -> buy and buy -> sell (cross-system only)
    leg_fuel: tuple[int, int] | None = None  # tank units of start -> buy and buy -> sell (None: plans stored before)
    via: list[str] = []  # the gates jumped to between buying and selling ([]: one system)

    @property
    def jump_cost(self) -> int:
        return sum(self.jump_costs)


def trade_units(buy_price: int, buy_volume: int, sell_price: int, sell_volume: int, cap: int, budget: float,
                max_batches: int = MAX_BATCHES, price_step: float = PRICE_STEP) -> tuple[int, int, int]:
    """
    (units, cost, revenue) of the most units worth trading, taken while the next one still earns something:
    the k-th transaction of `buy_volume` units costs `ceil(buy_price * (1 + price_step * k))` per unit and the k-th
    of `sell_volume` units pays `floor(sell_price * (1 - price_step * k))`. At most `cap` units (free hold), at most
    `max_batches` transactions per side, and a total cost within `budget`.
    """
    step = Fraction(str(price_step))
    cap = min(cap, max_batches * buy_volume, max_batches * sell_volume)
    units = cost = revenue = 0
    while units < cap:  # one run of equally priced units at a time
        pay = math.ceil(buy_price * (1 + step * (units // buy_volume)))
        get = math.floor(sell_price * (1 - step * (units // sell_volume)))
        run = min(cap, (units // buy_volume + 1) * buy_volume, (units // sell_volume + 1) * sell_volume) - units
        if budget != math.inf and pay > 0:
            run = min(run, int((budget - cost) // pay))
        if get <= pay or run <= 0:
            break
        units, cost, revenue = units + run, cost + run * pay, revenue + run * get
    return units, cost, revenue


def _trade_plan(good: str, buy: Quote, sell: Quote, deal: tuple[int, int, int], fuel: int, fuel_credits: int,
                seconds: int, modes: tuple[str, str], fuel_price: int, jump_costs: tuple[int, int],
                leg_fuel: tuple[int, int]) -> TradePlan:
    units, cost, revenue = deal
    profit = revenue - cost - fuel_credits - sum(jump_costs)
    return TradePlan(good=good, buy_market=buy.market, sell_market=sell.market, units=units,
                     buy_price=buy.purchase_price, sell_price=sell.sell_price, buy_volume=buy.trade_volume,
                     sell_volume=sell.trade_volume, cost=cost, revenue=revenue, fuel=fuel, fuel_cost=fuel_credits,
                     seconds=seconds, profit=profit, profit_per_hour=profit * 3600 / seconds, modes=modes,
                     fuel_price=fuel_price, jump_costs=jump_costs, leg_fuel=leg_fuel)
