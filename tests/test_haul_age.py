"""An old buy price: what a leg is worth less for it, how that ranks and refuses legs, and what the record keeps."""
from dataclasses import replace

from scripts.common.haul.age import share
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.impact import Impact
from scripts.common.haul.model import Quote, Ship
from scripts.common.haul.plan import Planner
from scripts.common.haul.trip import planned
from scripts.common.haul.universe import Universe

CFG = HaulConfig(age_haircut=0.0, min_profit=1_000, price_age=1e9, chain=1)
NOW = 100_000.0
SHIP = Ship("F1", "X1-H-M", 100, 30)


def universe(ages: dict[str, float]) -> Universe:
    """One system: markets A and B export IRON at the same price, read `ages` seconds ago; H imports it."""
    found = Universe()
    found.coords = {"X1-H-M": (0, 0), "X1-H-A": (10, 0), "X1-H-B": (40, 0)}
    for market, age in ages.items():
        found.set_market(market, [Quote(market, "IRON", "EXPORT", 100, 90, 100, NOW - age)])
    found.set_market("X1-H-M", [Quote("X1-H-M", "IRON", "IMPORT", 420, 400, 100, NOW)])
    return found


def legs(ages: dict[str, float], cfg: HaulConfig = CFG):
    return Planner(universe(ages), Impact(cfg), cfg, NOW).purchases(SHIP, funds=1_000_000)


def test_nothing_is_taken_off_up_to_the_grace_then_by_the_hour_up_to_the_most():
    assert share(CFG, 0) == share(CFG, CFG.buy_age_grace) == 0
    assert share(CFG, CFG.buy_age_grace + 1800) == CFG.buy_age_loss / 2
    assert share(CFG, 1e6) == CFG.buy_age_loss_max
    assert share(replace(CFG, buy_age_loss_max=0.0), 1e6) == 0


def test_a_farther_fresh_market_beats_a_nearer_one_read_hours_ago():
    ages = {"X1-H-A": 5 * 3600.0, "X1-H-B": 0.0}
    assert legs(ages, replace(CFG, buy_age_loss=0.0))[0].buy == "X1-H-A"

    best, other = legs(ages)

    assert (best.buy, best.discount) == ("X1-H-B", 0)
    assert other.discount == round((other.lots[0].revenue - other.lots[0].cost) * CFG.buy_age_loss_max)
    assert other.value == other.profit - other.discount and other.score < best.score


def test_the_minimum_is_of_the_discounted_value_and_the_record_keeps_both():
    ages = {"X1-H-A": 5 * 3600.0}
    (leg,) = legs(ages)
    assert legs(ages, replace(CFG, min_profit=leg.value + 1)) == []

    plan = planned(leg, universe(ages), NOW)

    assert plan.discounted == leg.value < leg.profit
    iron = plan.goods["IRON"]
    assert iron.market == "X1-H-A" and iron.buy_age == 5 * 3600 and iron.arrive_age > iron.buy_age
