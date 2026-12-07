from datetime import UTC, datetime, timedelta

import httpx
import pytest
from test_dispatcher import settle

from actors.buy_ships import (
    BUY_SHIPS_LEASE,
    BuyShipsState,
    buy_ships_job,
    count_types,
    missing_ships,
    offer_signature,
    pick_presence,
    remaining,
    ship_signature,
)
from actors.dispatcher import Dispatcher, DispatcherPolicy, JobRule
from actors.fetch import FetchShipsState, FetchShipyardState
from actors.jobs import JOBS, JobContext, ShipInfo
from harness.crash import Crash, assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from models.fleet.actions import PurchaseShipResponse
from models.systems.shipyard import Shipyard
from runtime.actor import StepContext
from runtime.cache import SHIPS_LIST_KEY, SqlFetchCache
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

T0 = datetime(2026, 1, 1, tzinfo=UTC)
SYSTEM = "X1-TEST"
A1, Y1, Y2 = "X1-TEST-A1", "X1-TEST-Y1", "X1-TEST-Y2"
WAYPOINTS = f"/systems/{SYSTEM}/waypoints"
MINER, HAULER, SURVEYOR = "SHIP_MINING_DRONE", "SHIP_LIGHT_HAULER", "SHIP_SURVEYOR"
HAULER_SPEC = dict(role="HAULER", frame="FRAME_LIGHT_FREIGHTER", reactor="REACTOR_CHEMICAL_I",
                   engine="ENGINE_ION_DRIVE_I", speed=15, fuel_capacity=400, cargo_capacity=80, mounts=(),
                   modules=("MODULE_CARGO_HOLD_II", "MODULE_CREW_QUARTERS_I"))
SURVEYOR_SPEC = dict(role="SURVEYOR", mounts=("MOUNT_SURVEYOR_I",), modules=(), cargo_capacity=0)


def world(credits: int = 300_000, price_step: int = 1_000) -> FakeServer:
    """
    A1 (0, 0): the command ship SHIP-1 and the probe SHIP-2 (speed 9, no tank).
    Y1 (30, 40) sells mining drones (40,000) and surveyors; Y2 (60, 0) sells light haulers (70,000) and dearer mining
    drones (45,000). Each purchase raises that type's price there by `price_step`.
    """
    server = FakeServer(credits=credits)
    server.add_waypoint(A1, 0, 0)
    server.add_waypoint(Y1, 30, 40)
    server.add_waypoint(Y2, 60, 0)
    server.add_shipyard(Y1, MINER, price=40_000, price_step=price_step)
    server.add_shipyard(Y1, SURVEYOR, price=25_000, **SURVEYOR_SPEC)
    server.add_shipyard(Y2, HAULER, price=70_000, price_step=price_step, **HAULER_SPEC)
    server.add_shipyard(Y2, MINER, price=45_000, price_step=price_step)
    server.add_ship("SHIP-1", A1)
    server.add_ship("SHIP-2", A1, role="SATELLITE", frame="FRAME_PROBE", fuel=0, fuel_capacity=0, speed=9,
                    cargo_capacity=0)
    return server


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


def new_ships(server: FakeServer) -> dict[str, tuple]:
    return {s.symbol: (s.role, s.location, s.status) for s in server.ships.values() if s.symbol.startswith("TESTER")}


# --- client and models --------------------------------------------------------------------------------------------

async def test_shipyard_shows_ships_only_with_a_ship_there_and_purchase_needs_presence_and_credits():
    server = world(credits=50_000)
    game = make_api(server.transport())
    far = await game.systems.get_shipyard(SYSTEM, Y1)
    assert [t.type for t in far.shipTypes] == [MINER, SURVEYOR] and far.ships is None and far.transactions is None
    with pytest.raises(httpx.HTTPStatusError) as refused:
        await game.fleet.purchase_ship(MINER, Y1)
    assert refused.value.response.json()["error"]["code"] == 4245  # no ship of ours there
    server.ships["SHIP-2"].location = Y1
    near = await game.systems.get_shipyard(SYSTEM, Y1)
    assert [(s.type, s.purchasePrice) for s in near.ships] == [(MINER, 40_000), (SURVEYOR, 25_000)]
    assert [m.symbol for m in near.ships[0].mounts] == ["MOUNT_MINING_LASER_I"]
    bought = await game.fleet.purchase_ship(MINER, Y1)
    assert isinstance(bought, PurchaseShipResponse)
    assert (bought.transaction.shipType, bought.transaction.price, bought.agent.credits) == (MINER, 40_000, 10_000)
    assert bought.ship.nav.waypointSymbol == Y1 and bought.ship.nav.status == "DOCKED"
    assert ship_signature(bought.ship) == offer_signature(near.ships[0])
    with pytest.raises(httpx.HTTPStatusError) as poor:
        await game.fleet.purchase_ship(MINER, Y1)
    assert poor.value.response.json()["error"]["code"] == 4216
    with pytest.raises(httpx.HTTPStatusError) as unsold:
        await game.fleet.purchase_ship(HAULER, Y1)
    assert unsold.value.response.json()["error"]["code"] == 4605
    assert "TESTER-3" in [s.symbol for s in await game.fleet.get_ships()]
    yards = await game.systems.list_waypoints(SYSTEM, traits="SHIPYARD")
    assert [w.symbol for w in yards] == [Y1, Y2]


def test_shipyard_model_matches_the_live_shape():
    """A trimmed copy of a live X1-DG43 shipyard read (with a ship there)."""
    part = {"name": "n", "description": "d", "condition": 1, "integrity": 1, "requirements": {"power": 1}, "quality": 1}
    shipyard = Shipyard.model_validate({
        "symbol": "X1-DG43-H55", "shipTypes": [{"type": MINER}, {"type": SURVEYOR}], "modificationsFee": 100,
        "transactions": [{"waypointSymbol": "X1-DG43-H55", "shipSymbol": MINER, "shipType": MINER, "price": 41467,
                          "agentSymbol": "TEACUP", "timestamp": "2026-12-06T15:56:59.090Z"}],
        "ships": [{"type": MINER, "name": "Mining Drone", "description": "d", "supply": "HIGH", "activity": "GROWING",
                   "purchasePrice": 42931,
                   "frame": {**part, "symbol": "FRAME_DRONE", "moduleSlots": 3, "mountingPoints": 2,
                             "fuelCapacity": 80},
                   "reactor": {**part, "symbol": "REACTOR_CHEMICAL_I", "powerOutput": 15},
                   "engine": {**part, "symbol": "ENGINE_IMPULSE_DRIVE_I", "speed": 9},
                   "modules": [{"symbol": "MODULE_CARGO_HOLD_I", "name": "n", "description": "d", "capacity": 15,
                                "requirements": {"slots": 1}}],
                   "mounts": [{"symbol": "MOUNT_MINING_LASER_I", "name": "n", "description": "d", "strength": 3,
                               "requirements": {"crew": 1}}],
                   "crew": {"required": 0, "capacity": 0}}]})
    assert shipyard.ships[0].modules[0].capacity == 15 and shipyard.transactions[0].price == 41467


# --- cache ------------------------------------------------------------------------------------------------------------

async def _fetch(server: FakeServer, cache: SqlFetchCache, state):
    ctx = StepContext(make_api(server.transport()), server.clock, cache=cache)
    async with Supervisor(ctx, StateStore.in_memory()) as supervisor:
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE, final.last_error
    return final


async def test_cache_keeps_ship_prices_across_price_less_reads():
    server = world()
    cache = SqlFetchCache(StateStore.in_memory().engine)
    server.ships["SHIP-2"].location = Y1
    priced = await _fetch(server, cache, FetchShipyardState(system=SYSTEM, waypoint=Y1))
    server.ships["SHIP-2"].location = A1
    server.clock.advance(300)
    bare = await _fetch(server, cache, FetchShipyardState(system=SYSTEM, waypoint=Y1))
    await _fetch(server, cache, FetchShipyardState(system=SYSTEM, waypoint=Y2))
    reader = cache.reader

    view = reader.shipyard(Y1)
    assert view.fetched_at == bare.fetched_at and view.prices_at == priced.fetched_at
    assert [s.purchasePrice for s in view.shipyard.ships] == [40_000, 25_000]  # kept from the priced read
    assert cache.lookup(FetchShipyardState(system=SYSTEM, waypoint=Y1))[0].ships is None  # the latest read, as is
    assert reader.shipyards(SYSTEM) == [Y1, Y2]
    assert reader.shipyards_selling(MINER, SYSTEM) == [Y1, Y2] and reader.shipyards_selling(HAULER) == [Y2]
    assert [(p.shipyard, p.purchase_price) for p in reader.ship_prices(MINER)] == [(Y1, 40_000)]  # Y2: never priced
    assert reader.ship_prices(MINER, since=priced.fetched_at + timedelta(seconds=1)) == []
    assert set(reader.ship_specs(SYSTEM)) == {MINER, SURVEYOR}
    assert reader.shipyard(Y2).prices_at is None

    # An older read (a retried step) changes nothing; a newer priced one replaces the prices.
    stale = FetchShipyardState(system=SYSTEM, waypoint=Y1, result=priced.result, fetched_at=T0 - timedelta(days=1))
    cache.store(stale)
    assert reader.shipyard(Y1).fetched_at == bare.fetched_at
    server.ships["SHIP-2"].location = Y1
    server.waypoints[Y1].shipyard[MINER].price = 39_000
    await _fetch(server, cache, FetchShipyardState(system=SYSTEM, waypoint=Y1))
    assert reader.ship_prices(MINER)[0].purchase_price == 39_000


# --- pure parts -------------------------------------------------------------------------------------------------------

def _spot(waypoint, x, y, speed=30, role="COMMAND", system=SYSTEM, signature="s"):
    from actors.buy_ships import Spot
    return Spot(system=system, waypoint=waypoint, x=x, y=y, speed=speed, role=role, signature=signature)


def test_pick_presence_prefers_the_soonest_unleased_ship_and_satellites_on_a_tie():
    s = BuyShipsState(order={MINER: 1}, system=SYSTEM, coords={Y1: (30, 40)})
    s.fleet = {"FAST": _spot(A1, 0, 0, speed=30), "PROBE": _spot(A1, 0, 0, speed=9, role="SATELLITE"),
               "THERE": _spot(Y1, 30, 40, speed=9), "ELSEWHERE": _spot("X2-B-1", 30, 40, system="X2-B")}
    assert pick_presence(s, Y1, {}) == "THERE"
    assert pick_presence(s, Y1, {ship_lease("THERE"): ["other"]}) == "FAST"
    s.fleet["FAST"] = _spot(A1, 0, 0, speed=9)
    assert pick_presence(s, Y1, {ship_lease("THERE"): ["other"]}) == "PROBE"  # same time: the satellite
    assert pick_presence(s, Y1, {ship_lease(x): ["other"] for x in ("THERE", "FAST", "PROBE")}) is None


def test_types_are_counted_from_known_types_then_signatures():
    sigs = {MINER: "drone|laser", SURVEYOR: "drone|surveyor"}
    ships = {"A": "drone|laser", "B": "drone|laser", "C": "drone|surveyor", "D": "frigate"}
    assert count_types(ships, sigs) == {MINER: 2, SURVEYOR: 1}
    assert count_types(ships, sigs, known_types={"D": HAULER}) == {MINER: 2, SURVEYOR: 1, HAULER: 1}
    s = BuyShipsState(order={MINER: 3, SURVEYOR: 1}, before=["A"], signatures=sigs,
                      fleet={sym: _spot(A1, 0, 0, signature=sig) for sym, sig in ships.items()})
    assert remaining(s) == {MINER: 2}  # A existed before; B and C are new
    s.fleet_target = True
    assert remaining(s) == {MINER: 1}  # the fleet has A and B


# --- the actor --------------------------------------------------------------------------------------------------------

async def test_buys_the_order_at_the_cheapest_known_shipyards_with_the_probe():
    server = world()
    final, calls = await run_actor(server, StateStore.in_memory(),
                                   BuyShipsState(order={MINER: 2, HAULER: 1}, ship="SHIP-2", system=SYSTEM))
    assert final.status is Status.DONE, final.last_error
    assert calls == len(server.calls)
    purchases = [c for c in server.calls if c == "POST /my/ships"]
    assert len(purchases) == 3
    # No price was known from afar, so miners come from the nearest shipyard selling them (Y1, 50 away).
    assert [(b.ship_type, b.shipyard, b.price, b.estimated) for b in final.bought] == [
        (MINER, Y1, 40_000, False), (MINER, Y1, 41_000, False), (HAULER, Y2, 70_000, False)]
    assert final.spent == 151_000 and final.skipped == {}
    assert new_ships(server) == {"TESTER-3": ("EXCAVATOR", Y1, "DOCKED"), "TESTER-4": ("EXCAVATOR", Y1, "DOCKED"),
                                 "TESTER-5": ("HAULER", Y2, "DOCKED")}
    assert server.snapshot()["credits"] == 300_000 - 151_000
    assert server.ships["SHIP-2"].location == Y2
    assert server.calls[:3] == ["GET /my/ships", f"GET {WAYPOINTS}", f"GET {WAYPOINTS}/{Y1}/shipyard"]
    # A shipyard is read again before each purchase (the price rises); the credits only once per visit.
    assert server.calls.count("GET /my/agent") == 2


async def test_picks_an_unleased_ship_and_claims_it():
    server = world()
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock)
    async with Supervisor(ctx, store) as supervisor:
        blocker = BuyShipsState(order={}, ship="SHIP-1")  # finishes at once; only to show the lease check
        assert ship_lease("SHIP-1") in blocker.claims() and BUY_SHIPS_LEASE in blocker.claims()
        state = BuyShipsState(order={SURVEYOR: 1})
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE, final.last_error
    assert final.ship == "SHIP-1"  # faster to Y1 than the probe
    assert final.system == SYSTEM and "GET /my/agent" in server.calls[:2]  # the system came from the headquarters
    assert [b.ship_type for b in final.bought] == [SURVEYOR]


async def test_lease_conflicts():
    server = world()
    ctx = StepContext(make_api(server.transport()), server.clock)
    async with Supervisor(ctx, StateStore.in_memory()) as supervisor:
        supervisor.add(BuyShipsState(order={MINER: 1}, ship="SHIP-2"))
        from runtime.leases import LeaseConflict
        with pytest.raises(LeaseConflict):  # one order at a time
            supervisor.add(BuyShipsState(order={HAULER: 1}, ship="SHIP-1"))


async def test_stops_at_the_credit_reserve_and_the_budget():
    server = world(credits=160_000)
    final, _ = await run_actor(server, StateStore.in_memory(),
                               BuyShipsState(order={MINER: 2, HAULER: 2}, ship="SHIP-2", credit_reserve=20_000))
    assert final.status is Status.DONE, final.last_error
    assert [b.ship_type for b in final.bought] == [MINER, MINER]  # 79,000 left: a hauler (70,000) would break 20,000
    assert "reserve" in final.skipped[HAULER]
    assert server.credits == 160_000 - 81_000

    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(),
                               BuyShipsState(order={MINER: 3}, ship="SHIP-2", max_total_price=85_000))
    assert final.spent == 81_000 and "max_total_price" in final.skipped[MINER]


async def test_skips_a_type_not_sold_in_the_system():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(),
                               BuyShipsState(order={"SHIP_EXPLORER": 1, SURVEYOR: 1}, ship="SHIP-2"))
    assert final.status is Status.DONE
    assert "not sold" in final.skipped["SHIP_EXPLORER"] and [b.ship_type for b in final.bought] == [SURVEYOR]


async def test_cached_prices_choose_the_cheaper_shipyard():
    """With a known lower price at Y2 (seen by another ship), miners are bought there although Y1 is nearer."""
    server = world()
    store = StateStore.in_memory()
    cache = sql_cache(store)
    server.waypoints[Y2].shipyard[MINER].price = 30_000
    server.ships["SHIP-1"].location = Y2
    await _fetch(server, cache, FetchShipyardState(system=SYSTEM, waypoint=Y2))
    server.ships["SHIP-1"].location = A1
    final, _ = await run_actor(server, store, BuyShipsState(order={MINER: 1}, ship="SHIP-2"),
                               cache=lambda _store: cache)
    assert [(b.shipyard, b.price) for b in final.bought] == [(Y2, 30_000)]


async def test_fleet_target_counts_ships_already_owned():
    server = world()
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, BuyShipsState(order={MINER: 1}, ship="SHIP-2"))
    assert len(final.bought) == 1
    again, _ = await run_actor(server, store, BuyShipsState(order={MINER: 2}, ship="SHIP-2", fleet_target=True))
    assert [b.ship_type for b in again.bought] == [MINER] and len(new_ships(server)) == 2


async def test_purchase_invalidates_the_cached_ship_list():
    server = world()
    store = StateStore.in_memory()
    cache = sql_cache(store)
    await _fetch(server, cache, FetchShipsState())
    assert cache.reader.list_snapshot(SHIPS_LIST_KEY) is not None
    calls = []
    original = cache.invalidate_list
    cache.invalidate_list = lambda key: (calls.append(key), original(key))
    final, _ = await run_actor(server, store, BuyShipsState(order={SURVEYOR: 1}, ship="SHIP-2"),
                               cache=lambda _store: cache)
    assert final.status is Status.DONE and calls == [SHIPS_LIST_KEY]
    assert cache.reader.list_snapshot(SHIPS_LIST_KEY) is None
    # Write-back (runtime/writeback.py): the purchase response's ship and agent are cached.
    (bought,) = final.bought
    cached = cache.reader.ship(bought.symbol)
    assert cached is not None and cached.fetched_at == server.clock.now()
    assert cache.reader.agent().value.credits == server.credits


# --- crash safety -----------------------------------------------------------------------------------------------------

def order() -> BuyShipsState:
    return BuyShipsState(order={MINER: 2, HAULER: 1}, ship="SHIP-2")


async def test_crash_safe():
    report = await assert_crash_safe(world, order)
    assert report.scenarios == 2 * report.reference_calls


async def test_crash_safe_with_sql_cache():
    await assert_crash_safe(world, order, cache=sql_cache)


async def test_crash_safe_picking_the_ship_itself():
    await assert_crash_safe(world, lambda: BuyShipsState(order={SURVEYOR: 1, MINER: 1}), cache=sql_cache)


async def test_a_purchase_whose_response_was_lost_is_counted_not_repeated():
    reference_server = world()
    reference, _ = await run_actor(reference_server, StateStore.in_memory(), order())
    first_purchase = reference_server.calls.index("POST /my/ships")
    server, store, state = world(), StateStore.in_memory(), order()
    with pytest.raises(Crash):
        await run_actor(server, store, state, crash_at=first_purchase, mode="after")
    assert len(new_ships(server)) == 1  # applied by the server, never seen by the actor
    resumed, _ = await run_actor(server, store, actor_id=state.actor_id)
    assert resumed.status is Status.DONE, resumed.last_error
    assert len(new_ships(server)) == 3
    assert [(b.ship_type, b.estimated) for b in resumed.bought] == [(MINER, True), (MINER, False), (HAULER, False)]
    assert resumed.spent == reference.spent  # the lost one is estimated at its quote, which was the price paid


# --- the job ----------------------------------------------------------------------------------------------------------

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
                                                                                       SYSTEM, 1_000)
    assert buy_ships_job(probe, params, _context(server, cache, leases={BUY_SHIPS_LEASE: ["x"]})) is None
    assert buy_ships_job(probe, {**params, "system": "X1-OTHER"}, _context(server, cache)) is None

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
    rule = JobRule(job="buy_ships", frames=["FRAME_PROBE"], params={"order": {MINER: 2, HAULER: 1}})
    async with Supervisor(StepContext(make_api(server.transport()), server.clock, cache=cache), store) as supervisor:
        dispatcher = Dispatcher(supervisor, DispatcherPolicy(rules=[rule], rescan_seconds=None))
        await dispatcher.start()
        await settle(supervisor, dispatcher)
    jobs = [s for s in store.load() if s.kind == "buy_ships"]
    assert [j.status for j in jobs] == [Status.DONE]  # not started again once the fleet has the order
    assert sorted(r for r, _, _ in new_ships(server).values()) == ["EXCAVATOR", "EXCAVATOR", "HAULER"]
    assert jobs[0].ship == "SHIP-2" and jobs[0].fleet_target
