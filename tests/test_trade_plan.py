"""The trade planner: units, ranking by profit per hour, limits."""
from datetime import timedelta

import pytest
from support.trade import A1, B1, S1, S2, T0

from actors.trade import (
    DEFAULT_FUEL_PRICE,
    Quote,
    plan_trades,
    trade_units,
)

COORDS = {A1: (0, 0), B1: (20, 0), S1: (40, 0), S2: (0, 30)}


def quote(market: str, good: str = "COPPER", listing: str = "EXPORT", buy: int = 50, sell: int = 45,
          volume: int = 10, at=T0) -> Quote:
    return Quote(market=market, good=good, listing=listing, purchase_price=buy, sell_price=sell, trade_volume=volume,
                 at=at)


QUOTES = [quote(B1), quote(S1, listing="IMPORT", buy=130, sell=120), quote(S2, listing="IMPORT", buy=110, sell=100),
          quote(A1, good="FUEL", listing="EXCHANGE", buy=72, sell=64, volume=180)]


def plans(quotes=QUOTES, **kwargs):
    args = dict(free_cargo=40, credits=100_000, speed=30, fuel_capacity=400)
    return plan_trades(quotes, COORDS, A1, **(args | kwargs))


def test_trade_units_model_price_drift_and_limits():
    # 5% per transaction of 10 units: buy 50, 53, 55; sell 120, 114, 108; three transactions at most.
    assert trade_units(50, 10, 120, 10, cap=40, budget=10_000) == (30, 500 + 530 + 550, 1200 + 1140 + 1080)
    assert trade_units(50, 10, 120, 10, cap=40, budget=10_000, max_batches=5) == (40, 2_160, 4_440)
    assert trade_units(50, 10, 120, 10, cap=12, budget=10_000) == (12, 500 + 2 * 53, 1200 + 2 * 114)
    assert trade_units(50, 10, 120, 10, cap=40, budget=700) == (13, 500 + 3 * 53, 1200 + 3 * 114)  # credits
    assert trade_units(50, 10, 120, 5, cap=40, budget=10_000) == (15, 500 + 5 * 53, 600 + 570 + 540)  # sell volume
    assert trade_units(100, 10, 104, 10, cap=40, budget=10_000) == (10, 1_000, 1_040)  # drift ends the margin
    assert trade_units(50, 10, 120, 10, cap=40, budget=10_000, price_step=0) == (30, 1_500, 3_600)


def test_plan_ranks_by_profit_per_hour_and_counts_fuel():
    best, other = plans()
    assert (best.good, best.buy_market, best.sell_market, best.units) == ("COPPER", B1, S1, 30)
    assert (best.cost, best.revenue) == (1_580, 3_420)
    assert best.fuel == 20 + 20 and best.fuel_cost == 29  # 40 tank units at 72 per 100
    assert best.profit == 3_420 - 1_580 - 29
    assert best.seconds == 32 + 32 + 60 and best.profit_per_hour == pytest.approx(best.profit * 3600 / 124)
    assert (other.sell_market, other.fuel) == (S2, 20 + 36)
    assert plans(quotes=QUOTES[:3])[0].fuel_cost == 40 * DEFAULT_FUEL_PRICE // 100  # no FUEL price known


def test_plan_prefers_the_faster_route_per_hour():
    far = quote(S1, listing="IMPORT", buy=130, sell=125)  # pays a little more, but S1 is now far away
    coords = COORDS | {S1: (400, 0)}
    best = plan_trades([quote(B1), far, QUOTES[2]], coords, A1, free_cargo=40, credits=None, speed=30,
                       fuel_capacity=400)[0]
    assert best.sell_market == S2


def test_plan_respects_credits_and_the_reserve():
    assert plans(credits=10_029 + 700, credit_reserve=10_000)[0].units == 13  # 700 left after fuel buys 13 units
    assert plans(credits=10_000, credit_reserve=10_000) == []
    assert plans(credits=None)[0].units == 30


def test_plan_respects_hold_trade_volume_and_min_profit():
    assert plans(free_cargo=5)[0].units == 5
    assert plans(free_cargo=0) == []
    assert plans(max_batches=1)[0].units == 10
    best = plans()[0]
    assert [p.sell_market for p in plans(min_profit=best.profit)] == [S1]
    assert plans(min_profit=best.profit + 1) == []


def test_plan_ignores_stale_prices_and_never_buys_imports():
    stale = [quote(B1, at=T0 - timedelta(hours=2)), *QUOTES[1:]]
    assert plans(quotes=stale, since=T0 - timedelta(hours=1)) == []
    assert plans(quotes=stale, since=None) != []
    only_imports = [quote(S1, listing="IMPORT", buy=10, sell=120), quote(S2, listing="IMPORT", buy=110, sell=100)]
    assert [(p.buy_market, p.sell_market) for p in plans(quotes=only_imports)] == []
