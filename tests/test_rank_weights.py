"""The target intervals: the anchors, the floor, distance, never-read and unearning markets, and setting them live."""
from datetime import UTC, datetime, timedelta

import pytest
from support.hq import running_hq

from actors.market_rank import Market, RankWeights, scores
from actors.market_rank.base import weights_of
from hq.ranking import Ranker

NOW = datetime(2026, 1, 1, tzinfo=UTC)
W = RankWeights()


def read(minutes: float, symbol: str = "M", system: str = "S") -> Market:
    return Market(symbol, system, NOW - timedelta(minutes=minutes), False)


def due_after(weight: float, jumps: int = 0, w: RankWeights = W) -> float:
    """The age at which a market `jumps` away is due, where the typical one has none."""
    around = [read(0, f"T{i}", "H") for i in range(3)]
    for age in range(1, 3000):
        if scores([*around, read(age)], {"M": weight}, {"H": 0, "S": jumps}, None, NOW, w):
            return age
    raise AssertionError("never due")


def test_the_best_is_due_after_40_minutes_the_median_after_180_and_the_worst_after_13_and_a_half_hours():
    found = weights_of({f"M{i}": float(i) for i in range(1, 102)}, W)
    assert [W.best_interval / found[m] for m in ("M101", "M51", "M1")] == pytest.approx([40, 180, 810])
    assert list(found.values()) == sorted(found.values())
    assert [due_after(found[m]) for m in ("M101", "M51")] == [40, 180]


def test_markets_nothing_is_earned_at_have_the_weight_of_the_worst_and_are_not_ranked():
    found = weights_of({"A": 0, "B": 0, "C": 0, "D": 5, "E": 9}, W)
    assert found["A"] == found["C"] == found["D"] == pytest.approx((40 / 180) ** 2) and found["E"] == 1


def test_no_market_is_due_later_than_the_max_interval_however_little_it_earns_or_far_it_is():
    worst = (40 / 180) ** 2  # 810 min at the typical distance
    assert due_after(worst) == due_after(worst, jumps=30) == due_after(1.0, jumps=100) == 360
    assert due_after(worst, jumps=30, w=RankWeights(max_interval=600)) == 600


def test_a_market_past_the_cap_goes_before_any_that_is_not_but_after_the_never_read():
    markets = [read(360, "OLD"), read(350, "FAST"), Market("N", "S", None, False)]
    found = scores(markets, {"OLD": (40 / 180) ** 2, "FAST": 1.0}, {"S": 0}, None, NOW, W)
    assert sorted(found, key=found.get) == ["FAST", "OLD", "N"]
    assert (found["OLD"], found["FAST"]) == (101, 350 / 40)


def test_far_markets_are_read_less_and_none_more_often_than_the_best_interval():
    assert due_after(1.0, jumps=5) == 80
    around = [read(0, f"T{i}", "H") for i in range(3)]
    far = {"S": 0, "H": 5}  # the typical market is 5 jumps away: the near one would be due after 20 min
    assert scores([*around, read(39)], {"M": 1.0}, far, None, NOW, W) == {}
    assert scores([*around, read(40)], {"M": 1.0}, far, None, NOW, W) == {"M": 1.0}


def test_a_never_read_market_comes_first():
    markets = [Market("N", "F", None, False), read(10_000)]
    found = scores(markets, {"M": 1.0}, {"S": 0}, None, NOW, W)
    assert found["N"] == 100 + W.never_age / W.best_interval >= found["M"]


@pytest.mark.parametrize("values", [{"best_interval": 0}, {"best_interval": 200}, {"median_interval": 30},
                                    {"max_interval": 100}])
def test_bad_intervals_are_refused(values):
    with pytest.raises(ValueError):
        RankWeights.from_dict(values)


def test_the_retired_weights_still_load():
    assert RankWeights.from_dict({"weight_floor": 0.1, "never_weight": 0.2, "queue_factor": 10}).queue_factor == 10


async def test_the_intervals_can_be_set_while_running_and_stay_valid():
    async with running_hq() as hq:
        ranker = Ranker(hq.cache.engine, hq.supervisor, hq.server.clock)
        hq.app.state.hq.ranking = ranker
        ranker.settings.replace({"weight_mid": 0.2})  # stored by the weights before the intervals
        ranker.reload()
        body = (await hq.http.put("/scouting/ranking/settings", json={"median_interval": 240})).json()
        assert (body["median_interval"], body["best_interval"]) == (240, 40)
        refused = await hq.http.put("/scouting/ranking/settings", json={"best_interval": 300})
        assert (refused.status_code, refused.json()["code"]) == (422, "invalid_weights")
        ranker.reload()
        assert (ranker.weights.median_interval, ranker.weights.best_interval) == (240, 40)
        assert ranker.weights.max_interval == 360
        body = (await hq.http.put("/scouting/ranking/settings", json={"max_interval": 300})).json()
        assert (body["max_interval"], body["median_interval"]) == (300, 180)  # a PUT replaces the earlier one
        refused = await hq.http.put("/scouting/ranking/settings", json={"max_interval": 100})
        assert (refused.status_code, refused.json()["code"]) == (422, "invalid_weights")
