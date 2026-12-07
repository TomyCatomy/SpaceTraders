import asyncio
from datetime import timedelta

from actors.dispatcher import Dispatcher, DispatcherPolicy, JobRule
from actors.fetch import FetchWaypointsState
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.scout import (
    MAX_FAILURES_IN_ROW,
    ScoutMarketsState,
    ScoutPhase,
    ScoutProbe,
    ScoutProbeState,
    assign_markets,
    restart_backoff,
    scout_job,
)
from client.scheduler import Priority, request_priority
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

WAYPOINTS = "/systems/X1-TEST/waypoints"
REFRESH = timedelta(minutes=15)


def market_get(waypoint: str) -> str:
    return f"GET {WAYPOINTS}/{waypoint}/market"


def world(drift: int = 0) -> FakeServer:
    """
    Markets M1 (0, 0), M2 (40, 0), M3 (80, 0) in a row, M4 (0, 300) far off; Z9 has no market.
    Probes (no fuel tank, speed 9): P1 at M1, P2 at M4. Each market trades IRON_ORE, drifting by `drift` per 10 min.
    """
    server = FakeServer()
    for symbol, x, y in [("X1-TEST-M1", 0, 0), ("X1-TEST-M2", 40, 0), ("X1-TEST-M3", 80, 0), ("X1-TEST-M4", 0, 300)]:
        server.add_waypoint(symbol, x, y)
        server.add_good(symbol, "IRON_ORE", price=100, drift=drift)
    server.add_waypoint("X1-TEST-Z9", 500, 500, sells_fuel=False)
    for ship, where in [("P1", "X1-TEST-M1"), ("P2", "X1-TEST-M4")]:
        server.add_ship(ship, where, status="IN_ORBIT", fuel=0, fuel_capacity=0, speed=9)
    return server


COORDS = {"A": (0, 0), "B": (10, 0), "C": (20, 0), "D": (0, 100), "E": (5, 100)}


# --- assignment ------------------------------------------------------------------------------------------------

def test_assign_one_market_per_probe_when_there_are_enough_probes():
    positions = {"P1": "A", "P2": "D", "P3": "C"}
    assert assign_markets(positions, ["A", "D"], COORDS) == {"P1": ["A"], "P2": ["D"]}  # P3 idle


def test_assign_clusters_and_orders_them_as_tours_when_probes_are_few():
    positions = {"P1": "A", "P2": "E"}
    assert assign_markets(positions, ["C", "B", "A", "D", "E"], COORDS) == {"P1": ["A", "B", "C"], "P2": ["E", "D"]}
    assert assign_markets({"P1": "C"}, ["A", "B", "C"], COORDS) == {"P1": ["C", "B", "A"]}
    assert assign_markets({"P1": "A"}, [], COORDS) == {}


# --- one probe -------------------------------------------------------------------------------------------------

def record_times(server: FakeServer) -> list[tuple[timedelta, str]]:
    start = server.clock.now()
    log: list[tuple[timedelta, str]] = []
    server.on_request = lambda call: log.append((server.clock.now() - start, call))
    return log


async def test_parked_probe_reads_its_market_once_per_refresh_and_nothing_else():
    server = world()
    log = record_times(server)
    probe = ScoutProbeState(ship="P1", system="X1-TEST", markets=["X1-TEST-M1"], refresh=REFRESH, max_rounds=4)
    final, _ = await run_actor(server, StateStore.in_memory(), probe)
    assert final.status is Status.DONE and final.reads == 4 and final.rounds == 4
    # The first round finds the ship (already there: no navigation), later rounds are one market read each.
    assert [c for _, c in log] == ["GET /my/ships/P1", "GET " + WAYPOINTS, *[market_get("X1-TEST-M1")] * 4]
    reads = [t for t, c in log if c.endswith("/market")]
    margin = timedelta(seconds=1)  # StepContext.wait_margin
    assert reads == [timedelta(0), REFRESH + margin, 2 * REFRESH + margin, 3 * REFRESH + margin]  # no drift
    assert final.last_market == "X1-TEST-M1" and final.last_goods_priced == 2  # FUEL and IRON_ORE, with prices


async def test_rotating_probe_visits_its_markets_in_turn_and_starts_a_round_at_most_once_per_refresh():
    server = world()
    log = record_times(server)
    rotation = ["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3"]
    probe = ScoutProbeState(ship="P1", system="X1-TEST", markets=rotation, refresh=REFRESH, max_rounds=2)
    final, _ = await run_actor(server, StateStore.in_memory(), probe)
    assert final.status is Status.DONE and final.reads == 6
    reads = [(t, c) for t, c in log if c.endswith("/market")]
    assert [c for _, c in reads] == [market_get(m) for m in rotation * 2]
    assert reads[3][0] >= REFRESH  # the first round's flights took less than REFRESH: the second waited
    assert reads[2][0] < REFRESH
    assert server.ships["P1"].location == "X1-TEST-M3" and server.ships["P1"].status == "IN_ORBIT"  # never docks


async def test_probe_requests_run_at_background_priority():
    server = world()
    priorities = []
    server.on_request = lambda call: priorities.append(request_priority.get())
    probe = ScoutProbeState(ship="P1", system="X1-TEST", markets=["X1-TEST-M2"], max_rounds=2)
    final, _ = await run_actor(server, StateStore.in_memory(), probe)
    assert final.status is Status.DONE
    assert ScoutProbe.priority == Priority.BACKGROUND
    assert priorities and set(priorities) == {Priority.BACKGROUND}  # the trip's requests too


async def test_probe_skips_a_market_it_cannot_read_and_gives_up_after_repeated_failures():
    server = world()
    server.waypoints["X1-TEST-M2"].marketplace = False  # reads answer 4001 (permanent)
    probe = ScoutProbeState(ship="P1", system="X1-TEST", markets=["X1-TEST-M1", "X1-TEST-M2"], max_rounds=2)
    final, _ = await run_actor(server, StateStore.in_memory(), probe)
    assert final.status is Status.DONE and final.reads == 2 and final.failures_in_row == 1
    assert "X1-TEST-M2" in final.last_problem

    probe = ScoutProbeState(ship="P1", system="X1-TEST", markets=["X1-TEST-M2"])  # unbounded, but always failing
    final, _ = await run_actor(server, StateStore.in_memory(), probe)
    assert final.status is Status.FAILED and "5 failures in a row" in final.last_error


# --- several probes --------------------------------------------------------------------------------------------

async def test_scout_markets_spawns_one_probe_per_cluster_and_fills_the_cache_with_fresh_prices():
    server = world(drift=3)
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    start = server.clock.now()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=cache)
    order = ScoutMarketsState(system="X1-TEST", ships=["P1", "P2"], refresh=REFRESH, max_rounds=3)
    async with Supervisor(ctx, store) as supervisor:
        supervisor.add(order)
        final = await supervisor.wait(order.actor_id)
    assert final.status is Status.DONE and final.failed == [] and final.idle == []
    assert final.assignment == {"P1": ["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3"], "P2": ["X1-TEST-M4"]}
    probes = [store.get(child) for child in store.children_of(order.actor_id)]
    assert sorted((p.ship, p.reads, p.status) for p in probes) == [("P1", 9, Status.DONE), ("P2", 3, Status.DONE)]

    for market in ["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3", "X1-TEST-M4"]:
        view = cache.reader.market(market)
        assert view.prices_at is not None and view.prices_at > start  # read again after the first round
        # The cached price is the one the server quoted at that read: 100, plus 3 per 10 minutes since the start.
        expected = 100 + 3 * ((view.prices_at - start) // server.drift_period)
        assert expected > 100
        assert [p.purchase_price for p in cache.reader.prices("IRON_ORE") if p.market == market] == [expected]


async def test_spare_probes_stay_free_and_the_parent_lends_nothing_once_the_probes_run():
    server = world()
    server.add_ship("P3", "X1-TEST-M2", status="IN_ORBIT", fuel=0, fuel_capacity=0)
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock)
    order = ScoutMarketsState(system="X1-TEST", ships=["P1", "P2", "P3"], markets=["X1-TEST-M1", "X1-TEST-M4"])
    async with Supervisor(ctx, store) as supervisor:
        supervisor.add(order)
        assert supervisor.leases.holders(ship_lease("P3")) == [order.actor_id]  # leased while assigning
        for _ in range(1000):
            if len(store.children_of(order.actor_id)) == 2:
                break
            await asyncio.sleep(0)
        children = {store.get(c).ship: c for c in store.children_of(order.actor_id)}
        leases = supervisor.leases.snapshot()
        assert leases == {ship_lease("P1"): [children["P1"]], ship_lease("P2"): [children["P2"]]}
        assert store.get(order.actor_id).idle == ["P3"]
        await supervisor.remove(order.actor_id)  # cancelling the parent stops the probes
        assert supervisor.leases.snapshot() == {} and store.load() == []


def close_market_on_first_read(server: FakeServer, market: str) -> None:
    """The market is listed as a marketplace when the parent assigns, but closed from its first read on (4001)."""
    def hook(call: str) -> None:
        if call == market_get(market):
            server.waypoints[market].marketplace = False
    server.on_request = hook


async def test_a_failed_probe_is_reported_and_the_others_keep_scouting():
    server = world()
    close_market_on_first_read(server, "X1-TEST-M4")
    final, _ = await run_actor(server, StateStore.in_memory(),
                               ScoutMarketsState(system="X1-TEST", ships=["P1", "P2"], max_rounds=6))
    # P2 gives up after MAX_FAILURES_IN_ROW (5) failed reads; P1 completes its 6 rounds meanwhile.
    assert final.status is Status.DONE and final.failed == ["P2"]
    assert final.assignment["P1"] == ["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3"]

    server = world()
    close_market_on_first_read(server, "X1-TEST-M4")
    final, _ = await run_actor(server, StateStore.in_memory(),
                               ScoutMarketsState(system="X1-TEST", ships=["P2"], markets=["X1-TEST-M4"]))
    assert final.status is Status.FAILED and "every probe failed" in final.last_error


async def test_scout_markets_rejects_unknown_markets_and_foreign_ships_without_spawning():
    store = StateStore.in_memory()
    final, _ = await run_actor(world(), store, ScoutMarketsState(system="X1-TEST", ships=["P1"],
                                                                 markets=["X1-TEST-Z9"]))
    assert final.status is Status.FAILED and "not marketplaces" in final.last_error
    final, _ = await run_actor(world(), store, ScoutMarketsState(system="X1-TEST", ships=["NOPE"]))
    assert final.status is Status.FAILED and "no ship NOPE" in final.last_error
    assert all(s.parent_id is None for s in store.load())


# --- crash safety ----------------------------------------------------------------------------------------------

async def test_scout_markets_is_crash_safe():
    def make_world() -> FakeServer:
        server = world()
        server.ships["P2"].location = server.ships["P2"].origin = server.ships["P2"].destination = "X1-TEST-M3"
        return server

    order = lambda: ScoutMarketsState(system="X1-TEST", ships=["P1", "P2"], refresh=REFRESH,  # noqa: E731
                                      markets=["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3"], max_rounds=2)
    report = await assert_crash_safe(make_world, order)
    assert report.scenarios == 2 * report.reference_calls
    await assert_crash_safe(make_world, order, cache=lambda store: SqlFetchCache(store.engine))


async def test_rotating_probe_is_crash_safe():
    order = lambda: ScoutProbeState(ship="P1", system="X1-TEST", refresh=REFRESH, max_rounds=2,  # noqa: E731
                                    markets=["X1-TEST-M1", "X1-TEST-M3"])
    await assert_crash_safe(world, order)


# --- restarting failed probes ------------------------------------------------------------------------------------

def test_restart_backoff_doubles_up_to_an_hour():
    assert [restart_backoff(n) for n in (0, 1, 2)] == [timedelta(minutes=1), timedelta(minutes=2),
                                                       timedelta(minutes=4)]
    assert restart_backoff(10) == timedelta(hours=1)


def close_market_for_reads(server: FakeServer, market: str, failing_reads: int) -> None:
    """The market answers its first `failing_reads` reads with 4001 (not a marketplace), then opens again."""
    reads = []

    def hook(call: str) -> None:
        if call == market_get(market):
            reads.append(call)
            server.waypoints[market].marketplace = len(reads) > failing_reads
    server.on_request = hook


async def test_a_failed_probe_is_restarted_while_the_others_keep_scouting():
    server = world()
    close_market_for_reads(server, "X1-TEST-M4", failing_reads=2 * MAX_FAILURES_IN_ROW)  # two probes' worth
    store = StateStore.in_memory()
    order = ScoutMarketsState(system="X1-TEST", ships=["P1", "P2"], markets=["X1-TEST-M1", "X1-TEST-M4"],
                              max_rounds=6)
    final, _ = await run_actor(server, store, order)
    assert final.status is Status.DONE and final.failed == [] and final.restart_at == {}
    assert final.restarts == {"P2": 2} and "5 failures in a row" in final.problems["P2"]
    probes = [store.get(c) for c in store.children_of(order.actor_id)]
    assert sorted((p.ship, p.status, p.reads) for p in probes) == [
        ("P1", Status.DONE, 6), ("P2", Status.DONE, 6), ("P2", Status.FAILED, 0), ("P2", Status.FAILED, 0)]
    assert all(p.markets == ["X1-TEST-M4"] for p in probes if p.ship == "P2")  # the same rotation each time


async def test_the_parent_holds_a_failed_probes_ship_until_the_restart_and_can_be_cancelled():
    server = world()
    close_market_on_first_read(server, "X1-TEST-M4")
    store = StateStore.in_memory()
    order = ScoutMarketsState(system="X1-TEST", ships=["P1", "P2"], markets=["X1-TEST-M1", "X1-TEST-M4"])
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        supervisor.add(order)
        for _ in range(20000):
            live = supervisor.get(order.actor_id)
            if live.restart_at:
                break
            await asyncio.sleep(0)
        assert live.restart_at and live.phase is ScoutPhase.COLLECT
        assert supervisor.leases.holders(ship_lease("P2")) == [order.actor_id]  # nobody else can take it meanwhile
        cancelled = await supervisor.cancel(order.actor_id)
        assert {s.status for s in cancelled} == {Status.CANCELLED, Status.FAILED}  # the failed probe stays FAILED
        assert supervisor.leases.snapshot() == {} and supervisor.snapshot() == []


async def test_a_probe_that_keeps_failing_is_given_up_after_max_restarts():
    server = world()
    close_market_on_first_read(server, "X1-TEST-M4")
    store = StateStore.in_memory()
    order = ScoutMarketsState(system="X1-TEST", ships=["P1", "P2"], markets=["X1-TEST-M1", "X1-TEST-M4"],
                              max_rounds=40, max_restarts=1)
    final, _ = await run_actor(server, store, order)
    assert final.status is Status.DONE and final.failed == ["P2"] and final.restarts == {"P2": 1}
    assert len(store.children_of(order.actor_id)) == 3  # P1, P2 and P2's one restart


async def test_restarting_probes_is_crash_safe():
    def make_world() -> FakeServer:
        server = world()
        close_market_on_first_read(server, "X1-TEST-M4")
        return server

    order = lambda: ScoutMarketsState(system="X1-TEST", ships=["P1", "P2"],  # noqa: E731
                                      markets=["X1-TEST-M1", "X1-TEST-M4"], max_rounds=5, max_restarts=1)
    report = await assert_crash_safe(make_world, order)
    assert report.scenarios == 2 * report.reference_calls


# --- the scout job -----------------------------------------------------------------------------------------------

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
    assert job.refresh == timedelta(minutes=10) and job.max_rounds is None and ship_lease("P1") in job.claims()
    # Once P1's probe runs, P2 (the only idle probe left) takes what is not covered.
    context = JobContext(now=server.clock.now(), cache=cache, idle_ships={"P2": p2}, running_states=lambda: [job])
    assert scout_job(p2, {}, context).markets == ["X1-TEST-M4"]
    # Every market covered: decline.
    other = ScoutProbeState(ship="P9", system="X1-TEST", markets=["X1-TEST-M4"])
    context = JobContext(now=server.clock.now(), cache=cache, idle_ships={"P2": p2},
                         running_states=lambda: [job, other])
    assert scout_job(p2, {}, context) is None
    # A ScoutMarkets about to restart a probe covers that probe's markets too.
    order = ScoutMarketsState(system="X1-TEST", ships=["P9"], phase=ScoutPhase.COLLECT,
                              assignment={"P9": ["X1-TEST-M4"]}, restart_at={"P9": server.clock.now()})
    context = JobContext(now=server.clock.now(), cache=cache, idle_ships={"P2": p2},
                         running_states=lambda: [job, order])
    assert scout_job(p2, {}, context) is None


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
    rule = JobRule(job="scout", params={"refresh": 900})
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
