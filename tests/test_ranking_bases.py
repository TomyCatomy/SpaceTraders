"""When the base scores are worked out anew: often while some marketplace has not been priced."""
from support.ranking import MARKETS, ranking_run

from actors.market_rank import RankStore, RankWeights
from hq.ranking import Ranker

WEIGHTS = RankWeights()
NEW = "X1-TEST-M9"


async def test_a_run_that_starts_without_prices_gets_scores_and_reads_without_waiting_for_base_hours():
    async with ranking_run(["P1"], WEIGHTS, priced=False) as run:
        first = await run.ranker.tick()
        assert not any(run.store.bases()[0].values())
        assert len(first.picks) == len(MARKETS)  # never read: due at once
        await run.until_asleep()
        run.server.clock.advance(600)
        await run.ranker.tick()
        assert any(run.store.bases()[0].values()) and run.store.priced_then() == set(MARKETS)
        read = run.probe("P1").reads
        run.server.clock.advance(3600)  # past the best market's target, far short of the others' with no score
        assert (await run.ranker.tick()).picks
        await run.until_asleep()
        assert run.probe("P1").reads > read


async def test_the_unpriced_cadence_survives_a_restart():
    async with ranking_run([], WEIGHTS, priced=False) as run:
        await run.ranker.tick()
        first = run.store.bases()[2]
        engine = run.ranker.store.engine
        restarted = Ranker(engine, run.supervisor, run.server.clock, WEIGHTS, RankStore(engine))
        run.server.clock.advance(599)
        await restarted.tick()
        assert restarted.store.bases()[2] == first
        run.server.clock.advance(1)
        await restarted.tick()
        assert restarted.store.bases()[2] > first


async def test_a_marketplace_that_appeared_since_brings_the_cadence_back():
    async with ranking_run([], WEIGHTS) as run:
        await run.ranker.tick()
        first = run.store.bases()[2]
        run.server.clock.advance(3600)
        await run.ranker.tick()
        assert run.store.bases()[2] == first  # all priced: base_hours
        source = run.ranker.source
        read = source.read

        def with_new(now, weights):
            found = read(now, weights)
            found.markets.append(found.markets[0]._replace(symbol=NEW, read_at=None))
            return found

        source.read = with_new
        await run.ranker.tick()
        assert run.store.bases()[2] > first
