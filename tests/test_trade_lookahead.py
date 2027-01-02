"""The lookahead search over a made-up universe, and the planner's batched unit count."""
import math
from fractions import Fraction

from actors.trade.lookahead import best_first_trade
from actors.trade.plan import TradePlan, trade_units


def route(buy: str, sell: str, profit: int, seconds: int = 100, good: str = "ORE") -> TradePlan:
    return TradePlan(good=good, buy_market=buy, sell_market=sell, units=1, buy_price=1, sell_price=2, buy_volume=1,
                     sell_volume=1, cost=1, revenue=profit + 1, fuel=0, fuel_cost=0, seconds=seconds, profit=profit,
                     profit_per_hour=profit * 3600 / seconds, leg_fuel=(0, 0))


class FakeUniverse:
    """Routes per system, flown wherever the ship is in it at the price listed."""
    def __init__(self, *routes: TradePlan):
        self.found = sorted(routes, key=lambda r: -r.profit / r.seconds)

    def routes(self, system: str) -> list[TradePlan]:
        return [r for r in self.found if r.buy_market.startswith(system + "-")]

    def leg(self, location: str, r: TradePlan):
        return r.profit, r.seconds, 0, "CRUISE"

    def plan(self, r: TradePlan, leg) -> TradePlan:
        return r


HOME, POOR, RICH = "X1-H-A", "X1-P-A", "X1-R-A"
UNIVERSE = FakeUniverse(route(HOME, POOR, 1000), route(HOME, RICH, 600), route("X1-R-B", HOME, 900, good="A"),
                        route(RICH, "X1-R-C", 900, good="B"))


async def test_the_best_trade_alone_strands_and_the_sequence_does_not():
    assert (await best_first_trade(UNIVERSE, HOME, 1)).sell_market == POOR
    assert (await best_first_trade(UNIVERSE, HOME, 5)).sell_market == RICH


async def test_a_used_market_side_is_not_traded_again():
    once = FakeUniverse(route(HOME, "X1-H-B", 500), route("X1-H-B", HOME, 1, good="BACK"),
                        route(HOME, "X1-H-C", 400, good="OTHER"))
    assert (await best_first_trade(once, HOME, 5)).sell_market == "X1-H-B"
    assert await best_first_trade(FakeUniverse(), HOME, 5) is None


def _one_by_one(buy, buy_volume, sell, sell_volume, cap, budget, batches=3, step=0.05):
    move, units, cost, revenue = Fraction(str(step)), 0, 0, 0
    while units < min(cap, batches * buy_volume, batches * sell_volume):
        pay = math.ceil(buy * (1 + move * (units // buy_volume)))
        get = math.floor(sell * (1 - move * (units // sell_volume)))
        if get <= pay or cost + pay > budget:
            break
        units, cost, revenue = units + 1, cost + pay, revenue + get
    return units, cost, revenue


def test_units_counted_in_runs_match_units_counted_one_by_one():
    for case in [(50, 7, 90, 13, 490, math.inf), (50, 60, 54, 20, 490, math.inf), (100, 10, 500, 10, 25, 1234),
                 (10, 3, 30, 5, 40, 0), (80, 12, 81, 12, 100, math.inf)]:
        assert trade_units(*case) == _one_by_one(*case), case
