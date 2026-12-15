"""The sourcing rule (actors/contract_plan/sourcing.py): buy, divert extraction operations, or both."""
from actors.contract_plan.sourcing import (
    MIN_WINDOW,
    BuyOption,
    ExtractOption,
    buy_cost,
    buy_seconds,
    decide,
    opportunity,
    window_of,
)

BUY = BuyOption(price=100, round_trip=400, hold=40)  # 80 units: 2 rounds, 800 s, 8,000 credits; window 1,600 s


def op(op_id="E1", rate=0.1, lead=200.0, profit_per_s=0.5, unit_value=10.0, **kw) -> ExtractOption:
    return ExtractOption(op_id=op_id, rate=rate, lead=lead, profit_per_s=profit_per_s, unit_value=unit_value, **kw)


def test_buying_costs_the_price_and_the_jumps_of_every_round_and_takes_rounds_of_trips():
    assert (buy_cost(BUY, 80), buy_seconds(BUY, 80), window_of(BUY, 80)) == (8_000, 800, 1_600)
    far = BuyOption(price=100, round_trip=400, hold=40, jump_cost=10_000)  # antimatter both ways, per round
    assert buy_cost(far, 80) == 8_000 + 2 * 10_000
    short = BuyOption(price=100, round_trip=100, hold=40)
    assert window_of(short, 5) == MIN_WINDOW.total_seconds()  # never less than the minimum window
    assert window_of(None, 80) == float("inf")


def test_an_operation_is_used_when_its_opportunity_cost_is_below_the_purchase_cost_and_covers_in_time():
    result = decide("IRON_ORE", 80, BUY, [op()])
    [choice] = result.choices
    assert (choice.op_id, choice.units, result.buy_units) == ("E1", 80, 0)
    assert choice.opportunity_cost == 800 == round(opportunity(op(), 80))  # the dearer of profit x time, value x units
    assert choice.seconds == 200 + 800 and result.buy_cost == 8_000 and "nothing is bought" in result.reason


def test_an_operation_whose_profit_is_worth_more_than_buying_is_left_alone():
    result = decide("IRON_ORE", 80, BUY, [op(profit_per_s=20.0)])  # 20/s x 800 s = 16,000 > 8,000
    assert result.choices == [] and result.buy_units == 80 and result.reason.startswith("buy only")


def test_the_profit_of_the_time_is_a_floor_of_the_goods_own_value():
    cheap_time = op(profit_per_s=0.01, unit_value=150.0)  # selling the units would give 150 each: more than buying
    assert opportunity(cheap_time, 80) == 12_000
    assert decide("IRON_ORE", 80, BUY, [cheap_time]).choices == []


def test_a_slow_operation_covers_what_it_yields_in_twice_the_buy_time_and_the_rest_is_bought():
    result = decide("IRON_ORE", 80, BUY, [op(rate=0.02)])  # 0.02 x (1,600 - 200) = 28 units in the window
    assert [(c.units, c.seconds) for c in result.choices] == [(28, 200 + 1_400)]
    assert result.buy_units == 52 and "52 units are bought as well" in result.reason


def test_an_operation_that_cannot_deliver_in_the_window_at_all_is_not_used():
    assert decide("IRON_ORE", 80, BUY, [op(lead=5_000.0)]).choices == []


def test_the_cheapest_operations_come_first_and_share_the_units():
    cheap = op("CHEAP", rate=0.03, profit_per_s=0.1, unit_value=5.0)  # 0.03 x 1,400 = 42 units
    dear = op("DEAR", rate=0.03, profit_per_s=0.5, unit_value=20.0)
    result = decide("IRON_ORE", 80, BUY, [dear, cheap])
    assert [(c.op_id, c.units) for c in result.choices] == [("CHEAP", 42), ("DEAR", 38)] and result.buy_units == 0


def test_never_buys_only_and_so_do_goods_no_operation_yields():
    assert decide("IRON_ORE", 80, BUY, [op()], mode="never").reason == "buy only: extraction is off"
    result = decide("IRON_ORE", 80, BUY, [])
    assert result.buy_units == 80 and "no running extraction yields it" in result.reason


def test_without_a_known_price_extraction_is_the_only_source():
    result = decide("IRON_ORE", 80, None, [op(profit_per_s=999.0)])
    assert [(c.units, result.buy_units) for c in result.choices] == [(80, 0)]
    assert result.buy_cost is None and "no known price" in result.reason


def test_jumps_are_counted_both_ways_on_either_side():
    far_buy = BuyOption(price=100, round_trip=400, hold=40, jump_cost=10_000)
    pricey = op(profit_per_s=5.0)  # 5/s x 800 s = 4,000: not below 8,000 / not eligible only if buying were cheaper
    assert decide("IRON_ORE", 80, BUY, [pricey]).choices  # 4,000 < 8,000
    assert decide("IRON_ORE", 80, BUY, [op(profit_per_s=5.0, jump_cost=3_000)]).choices == []  # 4,000 + 2 x 3,000
    assert decide("IRON_ORE", 80, far_buy, [op(profit_per_s=5.0, jump_cost=3_000)]).choices  # buying jumps too
