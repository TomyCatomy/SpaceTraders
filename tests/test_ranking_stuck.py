"""A ranking pass never waits for a probe whose step is in flight: what it posts is counted until it is taken."""
import asyncio
from dataclasses import replace

from support.ranking import MARKETS, Held, ranking_run

from actors.market_rank import RankWeights

DUE = {"best_interval": 10, "median_interval": 15}  # the markets, read 30 min ago, are all due
ONE = RankWeights(queue_factor=1, rate_per_minute=1, **DUE)
STATION = RankWeights(queue_factor=1, rate_per_minute=3, station_fraction=0.25, **DUE)


async def _stick(run, probes: int = 1) -> None:
    """Every request from here waits: wait until that many probes' steps are asking."""
    for _ in range(2000):
        if run.wire.waiting >= probes:
            return
        await asyncio.sleep(0)
    raise AssertionError("no probe asked for anything")


async def _tick(run):
    return await asyncio.wait_for(run.ranker.tick(), 5)


async def test_a_pass_completes_and_counts_the_reads_a_stuck_probe_has_yet_to_take():
    async with ranking_run(["P1"], ONE, Held) as run:
        run.wire.open.clear()
        [first] = (await _tick(run)).picks
        await _stick(run)
        run.ranker.defaults = replace(ONE, rate_per_minute=3)
        more = await _tick(run)
        assert (more.queued, len(more.picks)) == (1, 2)
        assert run.probe("P1").queued_markets() == [first.market]  # not taken yet
        again = await _tick(run)
        assert (again.queued, again.picks, again.plans) == (3, [], [])  # nothing queued twice
        assert [len(c) for c in run.ranker.outbox.pending.values()] == [1]
        run.wire.open.set()
        await run.until_asleep()
        assert run.probe("P1").reads == len(MARKETS) and not run.ranker.outbox.pending


async def test_a_station_given_to_a_stuck_probe_is_not_given_again():
    async with ranking_run(["P1", "P2"], replace(STATION, station_fraction=0), Held) as run:
        run.wire.open.clear()
        await _tick(run)
        await _stick(run, 2)
        run.ranker.defaults = STATION
        run.server.clock.advance(13 * 3600)  # the bases, and with them the stations, are worked out anew
        await _tick(run)
        posted = {key: len(changes) for key, changes in run.ranker.outbox.pending.items()}
        await _tick(run)
        assert {key: len(changes) for key, changes in run.ranker.outbox.pending.items()} == posted
        assert [run.probe(p).station for p in ("P1", "P2")] == [None, None]
        run.wire.open.set()
        await run.until_asleep()
        assert [run.probe(p).station is None for p in ("P1", "P2")].count(False) == 1


async def test_what_waits_for_a_removed_probe_is_forgotten():
    async with ranking_run(["P1"], ONE, Held) as run:
        run.wire.open.clear()
        await _tick(run)
        await _stick(run)
        run.ranker.defaults = replace(ONE, rate_per_minute=3)
        await _tick(run)
        assert run.ranker.outbox.pending
        await run.supervisor.remove(run.ids["P1"])
        await asyncio.sleep(0)
        assert not run.ranker.outbox.pending
        run.wire.open.set()
