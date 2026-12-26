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

CFG = HaulConfig(age_haircut=0.0, request_cost=0, ship_value=1.0)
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


def test_the_floor_is_a_share_of_the_cost_while_another_market_pays_more():
    assert floor(10, 700) >= 0.6 * 1_000
    assert 0.8 * 2_000 < floor(10, 2_000) < 0.9 * 2_000  # ... or of what the other one nets, when that is more


def test_a_price_nobody_else_is_known_to_beat_is_taken():
    assert floor(500, 300) == 300 and floor(500, None) == 0


def test_the_buy_market_holds_the_floor_only_when_nothing_else_can_be_reached():
    """Live: RELIC_TECH's sale collapsed and its exporter was the only other market in reach."""
    assert floor(10, 700, buy=FAR) == 0.6 * 1_000


def test_a_market_given_up_no_longer_holds_the_floor_and_the_last_try_has_none():
    assert floor(10, 700, refused=[FAR]) == 0
    assert floor(10, 700, tries=CFG.sale_tries) == 0


def leg(sell: str, revenue: int, profit: int | None = None) -> Leg:
    return Leg(None, sell, (Lot("IRON", 100, 0, revenue, 0, 1),), (), (), revenue if profit is None else profit, 60, 1)


def markets(legs: list[Leg], of: Haul | None) -> list[str]:
    return [found.sell for found in candidates(legs, of, CFG)]


def test_goods_never_go_back_to_where_they_were_bought_while_another_market_takes_them():
    """Live: BIOCOMPOSITES bought at X1-MD20-XX4Z went straight back there at half the price (-320k)."""
    legs = [leg(BUY, 180_000), leg(FAR, 120_000)]

    assert markets(legs, haul()) == [FAR]
    assert markets(legs, haul(tries=CFG.sale_tries)) == [FAR]
    assert markets([leg(BUY, 180_000)], haul()) == [BUY]  # ... the way out when there is none


def test_the_planned_market_is_left_only_for_one_paying_nearly_as_much():
    near, planned, as_good = leg(FAR, 80_000), leg(HERE, 130_000), leg("X1-A-G", 125_000)

    assert markets([near, as_good, planned], haul()) == ["X1-A-G", HERE]
    assert markets([near, planned], haul()) == [HERE]
    assert markets([near, leg(HERE, 40_000)], haul()) == [FAR]  # collapsed: under the cost share


def test_the_last_try_takes_the_best_price_first():
    legs = [leg(FAR, 80_000), leg(HERE, 130_000)]

    assert markets(legs, haul(tries=CFG.sale_tries)) == [HERE, FAR]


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
