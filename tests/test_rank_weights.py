"""The steep weight curve: its anchors, the worthless and the never-read markets, and setting it live."""
from datetime import UTC, datetime, timedelta

import pytest
from support.hq import running_hq

from actors.market_rank import Market, RankWeights, scores
from actors.market_rank.base import weights_of
from hq.ranking import Ranker

NOW = datetime(2026, 1, 1, tzinfo=UTC)
W = RankWeights()


def test_the_best_is_40_times_the_worst_and_10_times_the_70th_percentile():
    found = weights_of({f"M{i}": float(i) for i in range(1, 102)}, W)
    assert found["M101"] == 1 and found["M1"] == pytest.approx(1 / 40)
    assert found["M71"] == pytest.approx(0.1)
    assert list(found.values()) == sorted(found.values())


def test_markets_nothing_is_earned_at_have_the_floor_and_are_not_ranked():
    found = weights_of({"A": 0, "B": 0, "C": 0, "D": 5, "E": 9}, W)
    assert found["A"] == found["C"] == found["D"] == W.weight_floor and found["E"] == 1


def test_a_never_read_market_keeps_its_priority():
    markets = [Market("N", "S", None, False), Market("T", "S", None, False),
               Market("R", "S", NOW - timedelta(minutes=100), False)]
    found = scores(markets, {"T": 1.0, "R": 0.025}, {"S": 0}, None, NOW, W)
    assert found == {"N": W.never_weight * W.never_age, "T": W.never_age, "R": 2.5}


@pytest.mark.parametrize("values", [{"weight_floor": 0}, {"weight_floor": 0.5}, {"weight_mid_rank": 1},
                                    {"never_weight": 0}])
def test_bad_curves_are_refused(values):
    with pytest.raises(ValueError):
        RankWeights.from_dict(values)


async def test_the_curve_can_be_set_while_running_and_stays_valid():
    async with running_hq() as hq:
        ranker = Ranker(hq.cache.engine, hq.supervisor, hq.server.clock)
        hq.app.state.hq.ranking = ranker
        body = (await hq.http.put("/scouting/ranking/settings", json={"weight_mid": 0.2})).json()
        assert body["weight_mid"] == 0.2
        refused = await hq.http.put("/scouting/ranking/settings", json={"weight_floor": 0.5})
        assert (refused.status_code, refused.json()["code"]) == (422, "invalid_weights")
        assert ranker.weights.weight_mid == 0.2
