"""The haul planner (pure): price moves and recovery, filling a hold, keeping ships off each other, sales."""
from dataclasses import replace

import actors.sell  # noqa: F401 - registers sell_cargo
from actors.sequence import SequenceActor
from client.scheduler import Priority
from runtime.state import state_from_dict
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.impact import Impact
from scripts.common.haul.model import Flow, Quote, Ship
from scripts.common.haul.orders import buy_order, sell_order
from scripts.common.haul.plan import Planner
from scripts.common.haul.universe import Universe

CFG = HaulConfig(age_haircut=0.0, min_profit=1_000, half_life=3600.0, buy_step=0.07)  # the step asserted below
NOW = 100_000.0


def universe() -> Universe:
    """Two systems joined by a gate. A exports IRON and COPPER; H imports both, and pays most for IRON."""
    found = Universe()
    found.coords = {"X1-A-G": (0, 0), "X1-A-M": (10, 0), "X1-H-G": (0, 0), "X1-H-M": (10, 0), "X1-H-N": (400, 0)}
    found.set_gate("X1-H", "X1-H-G", {"X1-A": ("X1-A-G", 100)})
    found.set_gate("X1-A", "X1-A-G", {"X1-H": ("X1-H-G", 100)})
    found.set_market("X1-A-M", [Quote("X1-A-M", "IRON", "EXPORT", 100, 90, 100, NOW),
                                Quote("X1-A-M", "COPPER", "EXPORT", 100, 90, 100, NOW)])
    found.set_market("X1-H-M", [Quote("X1-H-M", "IRON", "IMPORT", 420, 400, 100, NOW),
                                Quote("X1-H-M", "COPPER", "IMPORT", 300, 280, 100, NOW)])
    return found


def test_a_trade_of_ours_moves_the_price_and_it_recovers_by_half_each_half_life():
    quote = Quote("X1-A-M", "IRON", "EXPORT", 100, 90, 100, NOW)
    impact = Impact(CFG, [Flow("X1-A-M", "IRON", "B", 200, NOW + 10)])

    assert impact.buy_price(quote, NOW + 10) > 110
    assert 106.5 < impact.buy_price(quote, NOW + 10 + CFG.half_life) < 107.5


def test_a_price_read_after_our_trade_recovers_from_what_it_showed():
    quote = Quote("X1-A-M", "IRON", "EXPORT", 111, 90, 100, NOW)
    impact = Impact(CFG, [Flow("X1-A-M", "IRON", "B", 200, NOW)])

    assert impact.buy_price(quote, NOW) == 111
    assert impact.buy_price(quote, NOW + 20 * CFG.half_life) < 101


def test_a_hold_is_filled_with_the_best_goods_first_and_jumps_and_back_again_are_paid():
    cfg = replace(CFG, max_batches=3)
    planner = Planner(universe(), Impact(cfg), cfg, NOW)
    leg = planner.purchases(Ship("F1", "X1-H-M", 490, 30), funds=10_000_000)[0]

    assert (leg.buy, leg.sell) == ("X1-A-M", "X1-H-M")
    assert leg.lots[0].good == "IRON" and {lot.good for lot in leg.lots} == {"IRON", "COPPER"}
    assert sum(lot.units for lot in leg.lots) == 490
    assert leg.via_buy == ("X1-A-G",) and leg.via_sell == ("X1-H-G",)
    assert leg.profit == sum(lot.revenue - lot.cost for lot in leg.lots) - 2 * CFG.jump_price


def test_another_ships_plan_makes_the_same_pair_worth_less():
    planner = Planner(universe(), Impact(CFG), CFG, NOW)
    first = planner.purchases(Ship("F1", "X1-H-M", 490, 30), funds=10_000_000)[0]
    again = Planner(universe(), Impact(CFG, first.flows), CFG, NOW)

    second = again.purchases(Ship("F2", "X1-H-M", 490, 30), funds=10_000_000)

    assert not second or second[0].profit < first.profit


def test_cargo_aboard_is_carried_to_where_it_pays_not_sold_back_where_it_is():
    found = universe()
    found.set_market("X1-A-M", [Quote("X1-A-M", "IRON", "EXPORT", 100, 90, 100, NOW)])
    planner = Planner(found, Impact(CFG), CFG, NOW)

    leg = planner.sales_of(Ship("F1", "X1-A-M", 490, 30), {"IRON": 490})[0]

    assert leg.sell == "X1-H-M" and leg.via_sell == ("X1-H-G",)


def test_the_jump_limit_is_part_of_the_path_it_remembers():
    found = universe()

    assert found.path("X1-H", "X1-A", 0) is None
    assert found.path("X1-H", "X1-A", 4) == ["X1-A"]


def test_old_prices_and_unknown_config_keys_are_left_out():
    planner = Planner(universe(), Impact(CFG), CFG, NOW + CFG.price_age + 1)

    assert planner.purchases(Ship("F1", "X1-H-M", 490, 30), funds=10_000_000) == []
    try:
        HaulConfig.from_dict({"nonsense": 1})
    except ValueError as error:
        assert "nonsense" in str(error)
    else:
        raise AssertionError("accepted an unknown key")


def test_a_haul_leg_goes_ahead_of_the_small_traders():
    leg = Planner(universe(), Impact(CFG), CFG, NOW).purchases(Ship("F1", "X1-H-M", 490, 30), funds=10_000_000)[0]

    for order in (buy_order("F1", leg), sell_order("F1", leg)):
        state = state_from_dict(order)
        assert SequenceActor.priority_for(state) == Priority.AHEAD

    assert SequenceActor.priority_for(state_from_dict({"kind": "sequence", "steps": []})) == Priority.INCOME


def crowded() -> Universe:
    """`universe()` plus more markets than any cut takes, all cheaper or dearer, in a system no gate leads to."""
    found = universe()
    for i in range(90):
        cheap, dear = f"X1-Z-E{i}", f"X1-Z-I{i}"
        found.coords |= {cheap: (i, 0), dear: (i, 5)}
        found.set_market(cheap, [Quote(cheap, "IRON", "EXPORT", 10, 5, 100, NOW)])
        found.set_market(dear, [Quote(dear, "IRON", "IMPORT", 9_100, 9_000, 100, NOW)])
    return found


def test_markets_out_of_a_ships_reach_do_not_crowd_out_those_within_it():
    planner = Planner(crowded(), Impact(CFG), CFG, NOW)

    legs = planner.purchases(Ship("F1", "X1-H-M", 490, 30), funds=10_000_000)

    assert [(leg.buy, leg.sell) for leg in legs] == [("X1-A-M", "X1-H-M")]
    assert planner.reachable == 1


def test_cargo_aboard_still_finds_a_buyer_when_the_dearest_are_out_of_reach():
    planner = Planner(crowded(), Impact(CFG), CFG, NOW)

    legs = planner.sales_of(Ship("F1", "X1-A-M", 490, 30), {"IRON": 490})

    assert legs[0].sell == "X1-H-M"
