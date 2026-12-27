"""The shortfall penalty: fitted on finished trips, bounded, reported, and ranked by only when asked."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from scripts.common.haul.config import HaulConfig
from scripts.common.haul.impact import Impact
from scripts.common.haul.model import Quote, Ship
from scripts.common.haul.penalty import Penalty, weighted_age
from scripts.common.haul.plan import Planner
from scripts.common.haul.record import Haul
from scripts.common.haul.refit import fit
from scripts.common.haul.trip import Actual, GoodPlan, LegPlan, planned
from scripts.common.haul.universe import Universe

NOW = datetime(2026, 12, 27, 12, tzinfo=UTC)
CFG = HaulConfig(penalty_min_trips=20)


def trip(seconds, short, expected=300_000, age=600, at=NOW, **more) -> Haul:
    good = GoodPlan(units=10, buy=100.0, buy_age=age, arrive_age=age, sell=200.0)
    plan = LegPlan(goods={"FOOD": good}, jumps=0, jump_cost=0, seconds=seconds)
    return Haul(ship="S-1", buy="A", sell="B", goods=["FOOD"], expected=expected,
                actual=round(expected * (1 - short)), requests=1, started_at=at, finished_at=at, plan=plan,
                traded=Actual(), **more)


def trips(n=60, per_hour=0.4, **more) -> list[Haul]:
    return [trip(s, per_hour * s / 3600, **more) for s in (300, 900, 1800) for _ in range(n // 3)]


def test_the_share_grows_with_duration_as_the_trips_show():
    found = fit(trips(), CFG)
    assert found.per_hour == pytest.approx(0.4, abs=0.01) and found.base == pytest.approx(0, abs=0.01)
    assert found.per_million == 0 and found.per_age_hour == 0  # neither varies
    assert found.share(1800, 300_000, 600) == pytest.approx(0.2, abs=0.01)


def test_too_few_trips_or_switched_off_is_no_penalty():
    assert fit(trips(15), CFG) is None
    assert fit(trips(), HaulConfig(penalty=False, penalty_min_trips=20)) is None


def test_only_planned_trips_since_the_start_and_within_the_window_count():
    old = trips(at=NOW - timedelta(days=1))
    assert fit(old, HaulConfig(penalty_min_trips=20, penalty_since=NOW.isoformat())) is None
    assert fit(old + trips(30, per_hour=0.2), HaulConfig(penalty_min_trips=20, penalty_window=30)).per_hour < 0.3
    assert fit(trips(leftover=True), CFG) is None
    assert fit([h.model_copy(update={"plan": None}) for h in trips()], CFG) is None


def test_the_numbers_stay_within_bounds():
    found = fit(trips(per_hour=10.0), CFG)
    assert found.per_hour <= 1.5 and abs(found.base) <= 0.3
    assert found.share(36_000, 10_000_000, 36_000) == CFG.penalty_max
    falling = fit(trips(per_hour=-0.4), CFG)
    assert falling.per_hour == 0 and falling.share(1800, 300_000, 600) == 0  # never more than expected


def test_a_time_without_a_zone_is_refused():
    with pytest.raises(ValueError, match="time zone"):
        HaulConfig.from_dict({"penalty_since": "2026-12-27T10:37:00"})


def test_the_age_of_several_lots_is_weighted_by_their_cost():
    assert weighted_age([(300, 100), (100, 500)]) == 200
    assert weighted_age([]) == 0


def test_a_share():
    model = Penalty(base=0.1, per_hour=0.2, per_million=0.5, per_age_hour=0.1, cap=0.5, trips=100)
    assert model.share(1800, 500_000, 3600) == pytest.approx(0.1 + 0.1 + 0.1 + 0.1)


def test_a_leg_is_reported_less_the_penalty_and_chosen_by_it_only_when_asked():
    universe = Universe()
    universe.coords = {"X1-H-M": (0, 0), "X1-H-A": (10, 0)}
    universe.set_market("X1-H-A", [Quote("X1-H-A", "IRON", "EXPORT", 100, 90, 100, 0.0)])
    universe.set_market("X1-H-M", [Quote("X1-H-M", "IRON", "IMPORT", 420, 400, 100, 0.0)])
    model = Penalty(base=0.3, per_hour=0, per_million=0, per_age_hour=0, cap=0.5, trips=100)
    cfg = HaulConfig(age_haircut=0.0, min_profit=1_000, price_age=1e9, chain=1)

    def leg(**more):
        config = replace(cfg, **more)
        planner = Planner(universe, Impact(config), config, 0.0, penalty=model)
        return planner.purchases(Ship("F1", "X1-H-M", 100, 30), funds=1_000_000)[0]

    reported, ranked = leg(), leg(penalty_rank=True)

    assert reported.short == ranked.short == round(reported.profit * 0.3)
    assert reported.value == reported.profit and ranked.value == ranked.corrected
    assert reported.corrected == reported.profit - reported.short and ranked.score < reported.score
    assert planned(reported, universe, 0.0).discounted == reported.corrected
