"""The sale floor and the markets a sale may head for (pure)."""
from dataclasses import replace
from datetime import UTC, datetime

from scripts.common.haul.config import HaulConfig
from scripts.common.haul.floor import candidates, floors
from scripts.common.haul.impact import Impact
from scripts.common.haul.model import Leg, Lot, Quote, Ship
from scripts.common.haul.plan import Planner
from scripts.common.haul.record import Haul, State
from scripts.common.haul.universe import Universe

CFG = HaulConfig(age_haircut=0.0, request_cost=0, ship_value=1.0, sell_step=0.04)  # the step the sales below assume
NOW = 100_000.0
BUY, HERE, FAR = "X1-A-B", "X1-A-S", "X1-A-F"


def planner(here: int, far: int | None, cfg: HaulConfig = CFG, far_at: float = NOW) -> Planner:
    found = Universe()
    found.coords = {BUY: (0, 0), HERE: (10, 0), FAR: (20, 0)}
    found.set_market(HERE, [Quote(HERE, "IRON", "IMPORT", here + 10, here, 100, NOW)])
    if far is not None:
        found.set_market(FAR, [Quote(FAR, "IRON", "IMPORT", far + 10, far, 100, far_at)])
    return Planner(found, Impact(cfg), cfg, NOW)


def haul(**values) -> Haul:
    at = datetime.now(UTC)
    base = dict(ship="F1", buy=BUY, sell=HERE, goods=["IRON"], expected=1, actual=0, requests=0, started_at=at,
                finished_at=at, paid={"IRON": 1_000}, planned=HERE)
    return Haul(**base | values)


def floor(here: int, far: int | None, **values) -> float:
    return floors(planner(here, far), Ship("F1", HERE, 100, 30), {"IRON": 100}, haul(**values))["IRON"]


CAP = 0.9 * 1_000


def test_no_unit_is_ever_under_cost_less_the_cap_whatever_was_given_up():
    for given_up in ({}, {"refused": [FAR]}, {"tries": CFG.sale_tries}, {"tries": 9, "refused": [FAR, HERE]}):
        assert floor(10, 700, **given_up) == CAP
    assert floor(500, 300) == CAP and floor(500, None) == CAP
    wider = planner(10, None, replace(CFG, max_loss=0.25))
    assert floors(wider, Ship("F1", HERE, 100, 30), {"IRON": 100}, haul())["IRON"] == 750


def test_below_cost_but_within_the_cap_only_when_no_other_market_nets_more():
    assert 950 < floor(10, 980) <= 980  # the other one nets more than the cap: nothing under that here
    assert floor(10, 920) <= 920 and floor(10, 800) == CAP
    assert floor(10, 2_000) > 0.8 * 2_000  # above cost: a clearly better market is worth moving for
    assert 1_000 <= floor(10, 1_050) <= 1_050  # ... and cost is not given up while another one nets it


def test_a_price_nobody_else_is_known_to_beat_is_taken_within_the_cap():
    assert floors(planner(500, 300), Ship("F1", HERE, 100, 30), {"IRON": 100}, haul(paid={}))["IRON"] <= 300
    assert floors(planner(500, None), Ship("F1", HERE, 100, 30), {"IRON": 100}, haul(paid={}))["IRON"] == 0


def leg(sell: str, revenue: int, profit: int | None = None) -> Leg:
    return Leg(None, sell, (Lot("IRON", 100, 0, revenue, 0, 1),), (), (), revenue if profit is None else profit, 60, 1)


def markets(legs: list[Leg], of: Haul | None) -> list[str]:
    return [found.sell for found in candidates(legs, of, CFG)]


def test_the_buy_market_is_a_market_like_any_other():
    legs = [leg(BUY, 180_000), leg(FAR, 120_000)]

    assert markets(legs, haul()) == [BUY, FAR]
    assert markets(legs, haul(tries=CFG.sale_tries)) == [BUY, FAR]


def test_the_planned_market_is_left_only_for_one_paying_nearly_as_much():
    near, planned, as_good = leg(FAR, 80_000), leg(HERE, 130_000), leg("X1-A-G", 125_000)

    assert markets([near, as_good, planned], haul()) == ["X1-A-G", HERE]
    assert markets([near, planned], haul()) == [HERE]
    assert markets([near, planned], haul(tries=CFG.sale_tries)) == [FAR, HERE]  # then the ranking alone


def test_a_sale_counts_only_the_transactions_that_hold_the_cap():
    """Our own selling moves the price (4 % a transaction): 1000, 960, 921.6, then under 900."""
    found = planner(1_000, None)
    ship = Ship("F1", BUY, 500, 30)

    assert found.sales_of(ship, {"IRON": 500}, least={"IRON": CAP})[0].lots[0].units == 300
    assert found.sales_of(ship, {"IRON": 500}, least={"IRON": 1_001}) == []


def test_sales_look_past_prices_older_than_price_age_unless_there_are_no_others():
    cfg = replace(CFG, price_age=100.0)
    stale = planner(100, 900, cfg, far_at=NOW - 1_000)

    assert [q.market for q in stale.dearest("IRON", HERE)] == [HERE]
    assert [q.market for q in planner(100, None, cfg).dearest("IRON", HERE)] == [HERE]


def test_the_report_of_an_earlier_version_still_loads():
    old = {"started_at": "2026-12-26T00:39:59Z", "open": {}, "legs": {"C": {
        "actor_id": "a", "side": "sell", "buy": None, "sell": HERE, "goods": ["IRON"], "expected": 0,
        "requests": 1, "started_at": "2026-12-26T12:00:00Z"}}}

    assert State.model_validate(old).legs["C"].stage == ""
