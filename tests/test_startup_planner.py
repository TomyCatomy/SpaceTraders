import time

from scripts.startup.planner import LeaderRule, Settings, Situation, choose, forecast
from scripts.startup.rates import FeedRate, MarketRate, Rates, TradeRate

FAB, ADV = "FAB_MATS", "ADVANCED_CIRCUITRY"
NEEDS = {FAB: 1238, ADV: 340}
MARKETS = {FAB: MarketRate(FAB, "X1-A", 1157, 1157, 20, 0.09, 0.3),
           ADV: MarketRate(ADV, "X1-B", 4267, 4267, 20, 0.08, 0.2)}
TRADE = TradeRate(40_000, 8, least_ship_hour=40_000)


def situation(rates=Rates(MARKETS, TRADE), needs=NEEDS, credits=2_600_000, **kwargs):
    return Situation(needs, credits, 1_000_000, rates, **kwargs)


def test_choice_is_no_slower_than_the_current_rule_and_fast():
    started = time.perf_counter()
    plan = choose(situation())
    assert time.perf_counter() - started < 1.0
    assert plan.forecast.hours is not None
    assert plan.current_forecast.hours is None or plan.forecast.hours <= plan.current_forecast.hours
    assert plan.current.ceilings == LeaderRule(3.0, 1.75)
    assert plan.forecast.lowest_cash >= 1_000_000


def test_forecast_of_one_lot():
    at = situation(needs={FAB: 20}, credits=1_100_000)
    result = forecast(at, Settings({FAB: 2.0}, 1, 0, 0))
    assert (result.hours, result.spend, result.lowest_cash) == (0.25, 23_140, 1_076_860)


def test_a_ceiling_below_the_price_never_buys():
    result = forecast(situation(needs={FAB: 20}), Settings({FAB: 0.5}, 4, 0, 0))
    assert result.hours is None and result.spend == 0 and result.left == 20


def test_no_trade_rate_buys_no_ships_and_stops_at_the_reserve():
    plan = choose(situation(Rates(MARKETS)))
    assert (plan.settings.traders, plan.settings.shuttles) == (0, 0)
    assert plan.forecast.hours is None and plan.forecast.lowest_cash >= 1_000_000
    assert plan.forecast.note == "not enough data yet: no trading income measured"


def test_no_market_rate_is_cautious():
    plan = choose(situation(Rates({FAB: MARKETS[FAB]}, TRADE)))
    assert plan.forecast.hours is None and ADV in plan.forecast.note
    assert plan.settings == Settings({FAB: 1.75, ADV: 1.75}, 4, 0, 0)


def test_feeding_shortens_the_gate_and_owned_shuttles_are_free():
    fed = Rates(MARKETS, TRADE, {g: FeedRate(g, 0.5, 20) for g in NEEDS})
    bare = forecast(situation(), Settings({FAB: 1.5, ADV: 1.5}, 4, 0, 0))
    owned = forecast(situation(fed, owned_shuttles=4), Settings({FAB: 1.5, ADV: 1.5}, 4, 0, 0))
    assert owned.hours < bare.hours
    assert choose(situation(fed)).forecast.hours <= choose(situation()).forecast.hours


def test_nothing_needed_is_done():
    assert choose(situation(needs={FAB: 0})).forecast.hours == 0


def test_buyers_that_cannot_buy_go_back_to_trading():
    poor = situation(needs={FAB: 100}, credits=1_000_000, pool_ships=2)  # every pool ship is wanted as a buyer
    result = forecast(poor, Settings({FAB: 2.0}, 4, 0, 0))
    assert result.hours is not None and result.note == ""
