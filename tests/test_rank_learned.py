"""The smart read order (actors/market_rank/use.py): off by default, every read market scored, in learned order."""
from datetime import UTC, datetime, timedelta

from support.ranking import MARKETS, ranking_run

from actors.market_rank import Market, RankWeights, priorities, scores

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def read(symbol: str, minutes: float | None) -> Market:
    return Market(symbol, "S", None if minutes is None else NOW - timedelta(minutes=minutes), False)


def test_a_likelier_and_faster_moving_market_counts_more():
    found = priorities({"A": 0.8, "B": 0.2, "C": 0.2, "D": 0.0}, {"A": 0.5, "B": 0.5, "C": 0.1, "D": 0.5})
    assert found["A"] > found["B"] > found["C"]
    assert found["D"] > 0  # no market is never read again


def test_every_read_market_is_scored_without_being_due_and_never_read_ones_first():
    markets = [read("A", 10), read("B", 30), read("C", None), read("JUST", 1), read("OLD", 30 * 24 * 60)]
    found = scores(markets, {}, {"S": 0}, None, NOW, RankWeights(), smart={"A": 1.0, "B": 0.1, "OLD": 1.0})
    assert set(found) == {"A", "B", "C", "OLD"}  # A and B are due by no interval
    assert found["C"] > found["OLD"] > found["A"] > found["B"]


def test_off_by_default():
    assert RankWeights().smart_reads is False
    assert scores([read("A", 10)], {}, {"S": 0}, None, NOW, RankWeights()) == {}


async def test_the_toggle_is_set_and_cleared_while_hq_runs():
    # Read 30 min ago: not due by the intervals (40 min at least), read all the same with the toggle on.
    async with ranking_run(["P1"], RankWeights()) as run:
        assert (await run.ranker.tick()).eligible == 0
        run.ranker.settings.replace({"smart_reads": True})
        found = await run.ranker.tick()
        assert run.ranker.weights.smart_reads is True
        assert found.eligible == len(found.picks) == len(MARKETS)
        await run.until_asleep()
        assert run.probe("P1").reads == len(MARKETS)
        run.server.clock.advance(1800)
        run.ranker.settings.replace({})
        assert (await run.ranker.tick()).eligible == 0
