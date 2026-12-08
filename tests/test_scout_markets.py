"""ScoutMarkets: spawning probes, failures, restarts with backoff, crash safety."""
import asyncio
from datetime import timedelta

from support.scout import REFRESH, market_get, world, world_with_shipyard

from actors.scout import (
    MAX_FAILURES_IN_ROW,
    ScoutMarketsState,
    ScoutPhase,
    ScoutProbeState,
    restart_backoff,
)
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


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


async def test_scout_markets_gives_each_probe_the_shipyards_in_its_rotation():
    server = world_with_shipyard()
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock)
    order = ScoutMarketsState(system="X1-TEST", ships=["P1", "P2"], refresh=REFRESH, max_rounds=1)
    async with Supervisor(ctx, store) as supervisor:
        supervisor.add(order)
        final = await supervisor.wait(order.actor_id)
    assert final.status is Status.DONE and final.shipyards == ["X1-TEST-M2"]
    probes = {p.ship: p for p in (store.get(child) for child in store.children_of(order.actor_id))}
    assert probes["P1"].shipyards == ["X1-TEST-M2"] and probes["P1"].shipyard_reads == 1
    assert probes["P2"].shipyards == [] and probes["P2"].shipyard_reads == 0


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
