"""The learned read targets (actors/market_rank/use.py): off by default, solved to a budget, for a share of systems."""
from datetime import timedelta

import pytest
from support.ranking import MARKETS, ranking_run

from actors.market_rank import Market, RankWeights, arm, history, scores, targets

SYSTEMS = {f"X1-S{i}-M": f"X1-S{i}" for i in range(400)}
P = {m: (i + 1) / 500 for i, m in enumerate(SYSTEMS)}


def test_off_by_default():
    assert targets(P, SYSTEMS, list(SYSTEMS), RankWeights()) == {}


def test_the_targets_come_to_the_budget_and_the_likelier_market_is_read_more_often():
    found = targets(P, SYSTEMS, list(SYSTEMS), RankWeights(reads_per_day=4000))
    assert sum(1440 / t for t in found.values()) == pytest.approx(4000, rel=0.01)
    ordered = [found[m] for m in SYSTEMS]  # by rising p
    assert ordered == sorted(ordered, reverse=True)
    assert min(ordered) >= 45 and max(ordered) <= 240  # all among the 1000 likeliest


def test_a_share_of_the_systems_gets_its_share_of_the_budget_the_same_each_time():
    w = RankWeights(reads_per_day=4000, learned_share=0.5)
    found = targets(P, SYSTEMS, list(SYSTEMS), w)
    assert set(found) == {m for m, s in SYSTEMS.items() if arm(s, 0.5)}
    assert 150 < len(found) < 250
    assert sum(1440 / t for t in found.values()) == pytest.approx(4000 * len(found) / 400, rel=0.01)
    assert found == targets(P, SYSTEMS, list(SYSTEMS), w)


def test_a_learned_target_replaces_the_interval_and_a_never_read_market_stays_first():
    from datetime import UTC, datetime
    now = datetime(2026, 1, 1, tzinfo=UTC)
    markets = [Market("A", "S", now - timedelta(minutes=100), False), Market("B", "S", None, False)]
    found = scores(markets, {}, {"S": 0}, None, now, RankWeights(), learned={"A": 50.0, "B": 500.0})
    assert found == {"A": 2.0, "B": 250.0}


def test_bad_settings_are_refused():
    for values in ({"reads_per_day": -1}, {"learned_share": 1.5}, {"learned_floor": 0}):
        with pytest.raises(ValueError):
            RankWeights.from_dict(values)


async def test_the_ranking_queues_by_the_learned_targets():
    # Read 30 min ago: not due by the intervals (40 min at least), due by a learned floor of 10 min.
    async with ranking_run(["P1"], RankWeights()) as run:
        assert (await run.ranker.tick()).eligible == 0
        run.ranker.settings.replace({"reads_per_day": 100_000, "learned_floor": 10})
        found = await run.ranker.tick()
        assert found.eligible == len(MARKETS) == len(run.ranker.learned.chance)
        assert all(0 < p < 1 for p in run.ranker.learned.chance.values())
        await run.until_asleep()
        run.server.clock.advance(3600)
        past = history(run.ranker.learned.engine, run.server.clock.now(), run.ranker.weights)
        assert set(past.rates) <= set(MARKETS)
