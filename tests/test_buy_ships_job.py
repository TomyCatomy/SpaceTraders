"""The buy_ships job and the dispatcher growing the fleet."""
from support.buy_ships import A1, HAULER, MINER, SYSTEM, T0, Y1, _fetch, new_ships, sql_cache, world
from support.dispatcher import settle

from actors.automation import Rule
from actors.buy_ships import (
    BUY_SHIPS_LEASE,
    buy_ships_job,
    missing_ships,
)
from actors.dispatcher import Dispatcher, DispatcherPolicy
from actors.fetch import FetchShipsState
from actors.jobs import JOBS, JobContext, ShipInfo
from harness.crash import make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


def _context(server: FakeServer, cache: SqlFetchCache, **leases) -> JobContext:
    return JobContext(now=server.clock.now(), cache=cache, leases=leases.get("leases", {}))


async def test_buy_ships_job_declines_when_satisfied_or_another_order_runs():
    server, store = world(), StateStore.in_memory()
    cache = sql_cache(store)
    probe = ShipInfo(symbol="SHIP-2", role="SATELLITE", frame="FRAME_PROBE", system=SYSTEM, waypoint=A1,
                     nav_status="DOCKED")
    params = {"order": {MINER: 1}, "credit_reserve": 1_000}
    assert JOBS.get("buy_ships").wants_context
    assert buy_ships_job(probe, params, JobContext(now=T0)) is None  # no cache
    assert buy_ships_job(probe, params, _context(server, cache)) is None  # no ship list cached yet
    await _fetch(server, cache, FetchShipsState())
    job = buy_ships_job(probe, params, _context(server, cache))
    assert (job.ship, job.order, job.fleet_target, job.system, job.credit_reserve) == ("SHIP-2", {MINER: 1}, True,
                                                                                       None, 1_000)  # anywhere
    assert buy_ships_job(probe, params, _context(server, cache, leases={BUY_SHIPS_LEASE: ["x"]})) is None
    assert buy_ships_job(probe, {**params, "system": "X1-OTHER"}, _context(server, cache)) is None
    assert buy_ships_job(probe, {**params, "shipyard": "X1-OTHER-Y9"}, _context(server, cache)) is None
    assert buy_ships_job(probe, {**params, "shipyard": Y1}, _context(server, cache)).shipyard == Y1

    final, _ = await run_actor(server, store, job, cache=lambda _store: cache)
    assert final.status is Status.DONE and len(new_ships(server)) == 1
    await _fetch(server, cache, FetchShipsState())  # the dispatcher's next scan
    assert buy_ships_job(probe, params, _context(server, cache)) is None  # satisfied
    assert buy_ships_job(probe, {"order": {MINER: 2}}, _context(server, cache)) is not None
    assert buy_ships_job(probe, {"order": {"SHIP_EXPLORER": 1}}, _context(server, cache)) is None  # not sold here
    # Cached: price 40,000 (read before the purchase) and 260,000 credits (written back from the purchase response).
    assert cache.reader.agent().value.credits == server.credits == 260_000
    assert buy_ships_job(probe, {"order": {MINER: 2}, "credit_reserve": 210_000}, _context(server, cache)) is not None
    assert buy_ships_job(probe, {"order": {MINER: 2}, "credit_reserve": 230_000}, _context(server, cache)) is None


def test_missing_ships_counts_by_signature():
    server = world()
    server.add_ship("M1", A1, role="EXCAVATOR", frame="FRAME_DRONE", reactor="REACTOR_CHEMICAL_I",
                    engine="ENGINE_IMPULSE_DRIVE_I", mounts=("MOUNT_MINING_LASER_I",),
                    modules=("MODULE_MINERAL_PROCESSOR_I", "MODULE_CARGO_HOLD_I"))
    from models.fleet.ship import Ship
    fleet = [Ship.model_validate(server._ship_json(s)) for s in server.ships.values()]
    spec = server.waypoints[Y1].shipyard[MINER]
    sig = "|".join([spec.frame, spec.reactor, spec.engine, ",".join(sorted(spec.mounts)),
                    ",".join(sorted(spec.modules))])
    assert missing_ships({MINER: 3, HAULER: 1}, fleet, {MINER: sig}) == {MINER: 2, HAULER: 1}


async def test_dispatcher_runs_the_job_on_the_probe_until_the_order_is_satisfied():
    server, store = world(), StateStore.in_memory()
    cache = sql_cache(store)
    rule = Rule.starting("buy_ships", frames=["FRAME_PROBE"], params={"order": {MINER: 2, HAULER: 1}})
    async with Supervisor(StepContext(make_api(server.transport()), server.clock, cache=cache), store) as supervisor:
        dispatcher = Dispatcher(supervisor, DispatcherPolicy(rules=[rule], rescan_seconds=None))
        await dispatcher.start()
        await settle(supervisor, dispatcher)
    jobs = [s for s in store.load() if s.kind == "buy_ships"]
    assert [j.status for j in jobs] == [Status.DONE]  # not started again once the fleet has the order
    assert sorted(r for r, _, _ in new_ships(server).values()) == ["EXCAVATOR", "EXCAVATOR", "HAULER"]
    assert jobs[0].ship == "SHIP-2" and jobs[0].fleet_target
