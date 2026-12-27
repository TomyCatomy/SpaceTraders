"""One hauler per (system, good, side): the live pile-up (several freighters buying a good in one system and selling
it into one market within minutes) cannot happen again."""
from datetime import UTC, datetime, timedelta

from scripts.common.haul.claims import claim, claimed, prune
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.impact import Impact
from scripts.common.haul.model import Flow, Quote, Ship
from scripts.common.haul.plan import Planner
from scripts.common.haul.universe import Universe

CFG = HaulConfig(age_haircut=0.0, min_profit=1_000, chain=1)  # one trip at a time: claims are what is tested
NOW = datetime(2026, 12, 26, 1, 0, tzinfo=UTC)
AT = NOW.timestamp()


def universe() -> Universe:
    """A exports LAB at two markets; SU and H import it; A also exports IRON."""
    found = Universe()
    found.coords = {w: (i, 0) for i, w in enumerate(
        ["X1-A-G", "X1-A-E1", "X1-A-E2", "X1-H-G", "X1-H-M", "X1-SU-G", "X1-SU-M"])}
    found.set_gate("X1-H", "X1-H-G", {"X1-A": ("X1-A-G", 100), "X1-SU": ("X1-SU-G", 100)})
    found.set_gate("X1-A", "X1-A-G", {"X1-H": ("X1-H-G", 100)})
    found.set_gate("X1-SU", "X1-SU-G", {"X1-H": ("X1-H-G", 100)})
    found.set_market("X1-A-E1", [Quote("X1-A-E1", "LAB", "EXPORT", 4000, 1900, 60, AT),
                                 Quote("X1-A-E1", "IRON", "EXPORT", 100, 90, 100, AT)])
    found.set_market("X1-A-E2", [Quote("X1-A-E2", "LAB", "EXPORT", 4100, 1900, 60, AT)])
    found.set_market("X1-H-M", [Quote("X1-H-M", "IRON", "IMPORT", 420, 400, 100, AT)])
    found.set_market("X1-SU-M", [Quote("X1-SU-M", "LAB", "IMPORT", 19000, 9000, 49, AT)])
    return found


def purchase(claims, ship: str):
    planner = Planner(universe(), Impact(CFG), CFG, AT, claimed(claims))
    return planner.purchases(Ship(ship, "X1-H-M", 490, 30), funds=10_000_000)


def test_the_next_ship_neither_buys_the_claimed_good_at_the_systems_other_exporter_nor_sells_it():
    claims = {}
    first = purchase(claims, "C8")[0]
    assert {lot.good for lot in first.lots} == {"LAB"}
    claim(claims, "C8", first, NOW, CFG.claim_hold)

    legs = purchase(claims, "CA")

    assert legs and all(lot.good != "LAB" for leg in legs for lot in leg.lots)


def test_a_claim_ends_after_the_expected_trade_and_the_recovery():
    claims = {}
    claim(claims, "C8", purchase(claims, "C8")[0], NOW, CFG.claim_hold)

    prune(claims, NOW + timedelta(seconds=CFG.claim_hold))
    assert claims
    prune(claims, NOW + timedelta(hours=3))
    assert not claims


def test_cargo_is_still_sold_where_another_ship_has_the_claim_but_it_counts_for_less():
    claims = {}
    claim(claims, "C8", purchase(claims, "C8")[0], NOW, CFG.claim_hold)
    ship = Ship("CA", "X1-A-E2", 490, 30)

    free = Planner(universe(), Impact(CFG), CFG, AT).sales_of(ship, {"LAB": 60})[0]
    taken = Planner(universe(), Impact(CFG), CFG, AT, claimed(claims, but="CA")).sales_of(ship, {"LAB": 60})[0]
    own = claimed(claims, but="C8")

    assert taken.sell == free.sell == "X1-SU-M" and taken.profit == free.profit
    assert taken.score < free.score and not own


def test_a_planned_trade_is_never_taken_as_already_in_a_price_read():
    quote = Quote("X1-SU-M", "LAB", "IMPORT", 19000, 9000, 49, AT)
    overdue = Impact(CFG, [Flow("X1-SU-M", "LAB", "S", 98, AT - 60, planned=True)])
    made = Impact(CFG, [Flow("X1-SU-M", "LAB", "S", 98, AT - 60)])

    assert overdue.sell_price(quote, AT) < 9000
    assert made.sell_price(quote, AT) >= 9000 - 1
