"""HQ's ranking service on the FakeServer: it queues reads and stations on idle probes and records the waterline."""
import asyncio
from datetime import timedelta

from support.hq import running_hq
from support.ranking import MARKETS, ranking_run

from actors.explore.needs import needs
from actors.explore.state import ExploreState, SystemRec
from actors.market_rank import Probe, RankWeights, choose
from actors.scout.probe_state import QueuedRead
from hq.ranking import Ranker
from hq.settings import HQSettings
from runtime.actor import StepContext

SYSTEM = "X1-TEST"
DUE = {"best_interval": 10, "median_interval": 15}  # the markets, read 30 min ago, are all due
STATION = RankWeights(station_fraction=0.25, **DUE)


TWO = RankWeights(queue_factor=1, rate_per_minute=2, **DUE)


async def test_a_tick_fills_a_queue_up_to_the_limit_and_records_the_waterline():
    async with ranking_run(["P1"], TWO) as run:
        found = await run.ranker.tick()
        assert len(found.picks) == 2 == found.longest and found.waterline > 0
        assert found.waterline_market not in {k.market for k in found.picks}
        await run.until_asleep()
        state = run.probe("P1")
        assert (state.reads, state.queue) == (2, []) and state.last_market in {k.market for k in found.picks}
        [row] = run.ranker.history.since(run.server.clock.now() - timedelta(hours=1))
        assert (row.added, row.waterline) == (2, found.waterline)


async def test_nothing_is_queued_before_it_is_due():
    async with ranking_run(["P1"], RankWeights()) as run:  # read 30 min ago, the floor is 40
        found = await run.ranker.tick()
        assert (found.picks, found.eligible, found.waterline) == ([], 0, 0.0)
        run.server.clock.advance(24 * 3600)
        assert len((await run.ranker.tick()).picks) == len(MARKETS)


async def test_queued_reads_count_and_a_paused_probe_is_given_none():
    async with ranking_run(["P1"], TWO) as run:
        await run.supervisor.pause(run.ids["P1"])
        found = await run.ranker.tick()
        assert (found.picks, found.eligible) == ([], 0) and run.probe("P1").queue == []


async def test_the_best_market_gets_its_own_probe_once_another_can_read_the_rest():
    async with ranking_run(["P1"], STATION) as run:
        await run.ranker.tick()
        assert run.probe("P1").station is None  # the only probe: the other markets would be left
        assert run.store.floor() == {SYSTEM: 2}
    async with ranking_run(["P1", "P2"], STATION) as run:
        await run.ranker.tick()
        await run.until_asleep()  # posted: taken when the probes wake
        stationed = [p for p in ("P1", "P2") if run.probe(p).station is not None]
        assert len(stationed) == 1
        probe = run.probe(stationed[0])
        assert probe.position == probe.station == probe.last_market


async def test_a_queued_market_read_by_someone_else_is_dropped():
    async with ranking_run(["P1"], TWO) as run:
        [read] = [QueuedRead(market=MARKETS[2], since=run.server.clock.now() - timedelta(hours=2))]
        found = choose([Probe("a", "P1", SYSTEM, None, (read,), None, True, 9, None)], {MARKETS[2]: 5.0},
                       {MARKETS[2]: SYSTEM}, {}, RankWeights(queue_factor=0),
                       {MARKETS[2]: run.server.clock.now()}, run.server.clock.now())
        assert [reads for _, reads in found.plans] == [[]]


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

