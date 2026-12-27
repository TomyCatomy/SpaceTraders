"""HQ's ranking service on the FakeServer: it queues reads and stations on idle probes and records the waterline."""
import asyncio
from datetime import timedelta

from support.hq import running_hq
from support.ranking import MARKETS, ranking_run

from actors.explore.needs import needs
from actors.explore.state import ExploreState, SystemRec
from actors.market_rank import RankWeights
from hq.ranking import Ranker
from hq.settings import HQSettings
from runtime.actor import StepContext

SYSTEM = "X1-TEST"
STATION = RankWeights(station_fraction=0.25, weight_floor=0.2)


async def test_a_tick_queues_reads_on_idle_probes_and_records_the_waterline():
    async with ranking_run(["P1"], RankWeights()) as run:
        found = await run.ranker.tick()
        [pick] = found.picks
        assert found.waterline > 0 and found.waterline_market != pick.market
        await run.until_asleep()
        state = run.probe("P1")
        assert (state.reads, state.queued, state.last_market) == (1, None, pick.market)
        [row] = run.ranker.history.since(run.server.clock.now() - timedelta(hours=1))
        assert (row.added, row.waterline) == (1, found.waterline)


async def test_a_queued_read_is_stored_with_the_probe_and_counts_as_queued():
    async with ranking_run(["P1"], RankWeights()) as run:
        await run.supervisor.pause(run.ids["P1"])
        await run.supervisor.update(run.ids["P1"], lambda s: setattr(s, "queued", MARKETS[2]))
        assert run.probe("P1").queued == MARKETS[2]
        found = await run.ranker.tick()
        assert (found.queued, found.picks) == (1, [])


async def test_the_best_market_gets_its_own_probe_once_another_can_read_the_rest():
    async with ranking_run(["P1"], STATION) as run:
        await run.ranker.tick()
        assert run.probe("P1").station is None  # the only probe: the other markets would be left
        assert run.store.floor() == {SYSTEM: 2}
    async with ranking_run(["P1", "P2"], STATION) as run:
        await run.ranker.tick()
        stationed = [p for p in ("P1", "P2") if run.probe(p).station is not None]
        assert len(stationed) == 1
        await run.until_asleep()
        probe = run.probe(stationed[0])
        assert probe.position == probe.station == probe.last_market


async def test_base_scores_are_kept_until_base_hours_pass():
    async with ranking_run(["P1"], STATION) as run:
        await run.ranker.tick()
        first = run.store.bases()
        run.server.clock.advance(3600)
        await run.ranker.tick()
        assert run.store.bases()[2] == first[2]
        run.server.clock.advance(12 * 3600)
        await run.ranker.tick()
        assert run.store.bases()[2] > first[2]


async def test_the_exploration_needs_the_stations_probes():
    async with ranking_run([], STATION) as run:
        run.store.save_floor({SYSTEM: 3})
        rec = SystemRec(system=SYSTEM, claimed_by="P0", depth=0, reached=True)
        state = ExploreState(probes=[], systems={SYSTEM: rec})
        ctx = StepContext(None, run.server.clock, ranked=run.store)
        assert (await needs(state, ctx, run.reader))[SYSTEM] == 3
        ctx.ranked = None
        assert (await needs(state, ctx, run.reader))[SYSTEM] < 3


async def test_the_route_shows_the_latest_addition_and_says_when_ranking_is_off():
    async with running_hq() as hq:
        assert (await hq.http.get("/scouting/ranking")).json()["latest"] is None
        ranker = Ranker(hq.cache.engine, hq.supervisor, hq.server.clock)
        hq.app.state.hq.ranking = ranker
        await ranker.tick()
        await asyncio.sleep(0)
        body = (await hq.http.get("/scouting/ranking")).json()
        assert body["latest"]["added"] == 0 and body["weights"]["station_fraction"] == 0.05


def test_hq_settings_turn_the_ranking_on_from_the_environment():
    assert HQSettings().ranked_reads is False and HQSettings.from_env({}).ranked_reads is True
    off = HQSettings.from_env({"HQ_RANKED_READS": "0", "HQ_RANKING": '{"jump_half": 3}'})
    assert not off.ranked_reads and RankWeights.from_dict(off.ranking).jump_half == 3

