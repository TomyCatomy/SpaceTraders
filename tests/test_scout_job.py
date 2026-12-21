"""The scout job and the dispatcher scouting with idle probes."""
import asyncio
from datetime import timedelta

from support.scout import WAYPOINTS, world, world_with_shipyard

from actors.automation import Rule
from actors.dispatcher import Dispatcher, DispatcherPolicy
from actors.fetch import FetchWaypointsState
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.scout import (
    ScoutMarketsState,
    ScoutPhase,
    ScoutProbeState,
    scout_job,
)
from harness.crash import make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


def probe_info(symbol: str, waypoint: str, **kwargs) -> ShipInfo:
    fields = dict(role="SATELLITE", frame="FRAME_PROBE", system="X1-TEST", nav_status="IN_ORBIT", fuel_capacity=0)
    return ShipInfo(symbol=symbol, waypoint=waypoint, **{**fields, **kwargs})


async def cached_world() -> tuple[FakeServer, SqlFetchCache]:
    server = world()
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    final, _ = await run_actor(server, store, FetchWaypointsState(system="X1-TEST", max_age=None),
                               cache=lambda _store: cache)
    assert final.status is Status.DONE
    return server, cache


def test_scout_job_is_registered_with_a_context():
    job = JOBS.get("scout")
    assert job.factory is scout_job and job.wants_context


async def test_scout_job_splits_uncovered_markets_between_idle_probes():
    server, cache = await cached_world()
    p1, p2 = probe_info("P1", "X1-TEST-M1"), probe_info("P2", "X1-TEST-M4")
    idle = {"P1": p1, "P2": p2}
    context = JobContext(now=server.clock.now(), cache=cache, idle_ships=idle)
    job = scout_job(p1, {"refresh": 600}, context)
    assert job.ship == "P1" and job.markets == ["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3"]
    assert job.shipyards == []  # no shipyard in this world (see the next test)
    assert job.refresh == timedelta(minutes=10) and job.max_rounds is None and ship_lease("P1") in job.claims()
    assert job.balanced  # no allow-list: it takes part in re-cuts
    # Once P1's probe runs, P2 (the only idle probe left) gets the same share it was counted for.
    context = JobContext(now=server.clock.now(), cache=cache, idle_ships={"P2": p2}, running_states=lambda: [job])
    assert scout_job(p2, {}, context).markets == ["X1-TEST-M4"]
    # A probe that is not balanced (here: covering M4) keeps its markets; P2 then shares M1-M3 with P1.
    other = ScoutProbeState(ship="P9", system="X1-TEST", markets=["X1-TEST-M4"])
    context = JobContext(now=server.clock.now(), cache=cache, idle_ships={"P2": p2},
                         running_states=lambda: [job, other])
    share = scout_job(p2, {}, context).markets
    assert share and "X1-TEST-M4" not in share and set(share) < set(job.markets)
    # A ScoutMarkets about to restart a probe covers that probe's markets too.
    order = ScoutMarketsState(system="X1-TEST", ships=["P9"], phase=ScoutPhase.COLLECT,
                              assignment={"P9": ["X1-TEST-M4"]}, restart_at={"P9": server.clock.now()})
    context = JobContext(now=server.clock.now(), cache=cache, idle_ships={"P2": p2},
                         running_states=lambda: [job, order])
    assert "X1-TEST-M4" not in scout_job(p2, {}, context).markets
    # More probes than markets: a newcomer whose share would be empty declines.
    full = [ScoutProbeState(ship=f"Q{i}", system="X1-TEST", markets=[m], balanced=True)
            for i, m in enumerate(["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3", "X1-TEST-M4"])]
    context = JobContext(now=server.clock.now(), cache=cache, idle_ships={"P2": p2}, running_states=lambda: full)
    assert scout_job(p2, {}, context) is None


async def test_scout_job_has_its_probe_read_the_shipyards_among_its_markets():
    server = world_with_shipyard()
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    await run_actor(server, store, FetchWaypointsState(system="X1-TEST", max_age=None), cache=lambda _store: cache)
    p1 = probe_info("P1", "X1-TEST-M1")
    job = scout_job(p1, {}, JobContext(now=server.clock.now(), cache=cache, idle_ships={"P1": p1}))
    assert "X1-TEST-M2" in job.markets and job.shipyards == ["X1-TEST-M2"]


async def test_scout_job_params_and_declines():
    server, cache = await cached_world()
    p1, p2 = probe_info("P1", "X1-TEST-M1"), probe_info("P2", "X1-TEST-M4")
    context = JobContext(now=server.clock.now(), cache=cache, idle_ships={"P1": p1, "P2": p2})
    # An allow-list: M4 is closer to P2, so P1's share is empty while P2 is idle too.
    assert scout_job(p1, {"markets": ["X1-TEST-M4"]}, context) is None
    assert scout_job(p2, {"markets": ["X1-TEST-M4"]}, context).markets == ["X1-TEST-M4"]
    alone = JobContext(now=server.clock.now(), cache=cache, idle_ships={"P1": p1})
    assert scout_job(p1, {"markets": ["X1-TEST-M4", "X1-TEST-Z9"]}, alone).markets == ["X1-TEST-M4"]
    assert scout_job(probe_info("P1", "X1-TEST-M1", fuel_capacity=400, role="COMMAND"), {}, alone) is None
    assert scout_job(probe_info("P1", "X1-TEST-M1", fuel_capacity=400), {}, alone).markets  # a SATELLITE
    assert scout_job(p1, {"system": "X1-OTHER"}, alone) is None  # probes do not jump
    assert scout_job(p1, {}, JobContext(now=server.clock.now())) is None  # no cache to plan from


async def test_scout_job_discovers_the_markets_first_with_one_probe():
    server = world()
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    p1, p2 = probe_info("P1", "X1-TEST-M1"), probe_info("P2", "X1-TEST-M4")
    context = JobContext(now=server.clock.now(), cache=cache, idle_ships={"P1": p1, "P2": p2})
    discovery = scout_job(p1, {}, context)
    assert discovery.markets == [] and discovery.ship == "P1"
    busy = JobContext(now=server.clock.now(), cache=cache, idle_ships={"P2": p2}, running_states=lambda: [discovery])
    assert scout_job(p2, {}, busy) is None  # one discovery at a time
    final, _ = await run_actor(server, store, discovery, cache=lambda _store: cache)
    assert final.status is Status.DONE and server.calls == ["GET " + WAYPOINTS]
    assert scout_job(p1, {}, context).markets == ["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3"]
    # Without a cache that keeps the waypoints, discovery fails (the dispatcher then backs off) instead of looping.
    final, _ = await run_actor(world(), StateStore.in_memory(), ScoutProbeState(ship="P1", system="X1-TEST",
                                                                                 markets=[]))
    assert final.status is Status.FAILED and "did not reach the cache" in final.last_error


async def test_dispatcher_scouts_with_idle_probes_without_overlap():
    server = world(drift=3)
    server.add_ship("CMD", "X1-TEST-M1", fuel=400)  # not a probe: the scout job declines it
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    start = server.clock.now()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=cache)
    markets = ["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3", "X1-TEST-M4"]
    rule = Rule.starting("scout", params={"refresh": 900})
    async with Supervisor(ctx, store) as supervisor:
        dispatcher = Dispatcher(supervisor, DispatcherPolicy(rules=[rule], rescan_seconds=None))
        await dispatcher.start()

        def probes() -> list[ScoutProbeState]:
            return [s for s in supervisor.running() if isinstance(s, ScoutProbeState) and s.markets]

        def all_priced() -> bool:
            views = [cache.reader.market(m) for m in markets]
            return all(v is not None and v.prices_at is not None and v.prices_at > start for v in views)

        for _ in range(20000):
            if len(probes()) == 2 and all_priced():
                break
            await asyncio.sleep(0)
        rotations = {p.ship: p.markets for p in probes()}
        assert rotations == {"P1": ["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3"], "P2": ["X1-TEST-M4"]}
        assert all_priced()
        # The first job was the discovery (P1, cache empty); P2 waited for it instead of discovering too.
        scouts = [s for s in store.load() if isinstance(s, ScoutProbeState)]
        assert sorted((s.ship, len(s.markets), s.status) for s in scouts) == [
            ("P1", 0, Status.DONE), ("P1", 3, Status.RUNNING), ("P2", 1, Status.RUNNING)]
        dispatcher.rescan()  # everything is covered and every probe busy: nothing new starts
        for _ in range(200):
            await asyncio.sleep(0)
        assert len([s for s in store.load() if isinstance(s, ScoutProbeState)]) == 3
        state = supervisor.get(dispatcher.actor_id)
        assert set(state.assignments) == {"P1", "P2"} and "CMD" not in state.assignments
