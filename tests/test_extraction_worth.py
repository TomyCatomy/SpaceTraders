"""`units_per_hour` (units) and `credits_per_hour` (units x the site's mean value per unit) in the extraction views."""
from actors.extraction import ExtractionState
from actors.extraction.site import SiteSpec
from actors.extraction.worth import rates

SITE = "X1-T-AST"


def state(prices: dict | None, sale: str = "here") -> tuple[ExtractionState, SiteSpec]:
    site = SiteSpec(waypoint=SITE, mode="MINE", sale=sale, sell_at=["X1-T-M"])
    s = ExtractionState(sites=[site])
    if prices is not None:
        s.sale_view[SITE] = {"using": sale, "prices": prices}
    return s, site


def test_credits_per_hour_is_units_times_the_mean_unit_value_of_the_way_it_sells():
    s, site = state({"IRON_ORE": {"here": 40.0, "transport": 10.0}, "COPPER_ORE": {"here": 60.0, "transport": 20.0}})
    assert rates(s, site, 0.1) == {"units_per_hour": 360.0, "credits_per_hour": 18000.0}


def test_credits_per_hour_is_none_while_no_value_is_known():
    s, site = state(None)
    assert rates(s, site, 0.1) == {"units_per_hour": 360.0, "credits_per_hour": None}
