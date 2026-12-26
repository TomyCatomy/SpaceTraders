"""BuildGate: supplying a construction site in rounds within a budget, with climbing prices; crash replay; the job."""
from datetime import timedelta
from types import SimpleNamespace

from support.gate import A1, D44, F53, GATE, SUPPLY, build, gate_world, priced_cache
from support.trade import seed

from actors.build_gate import BuildGateState, GatePhase, gate_job, plan_batches, unit_budget
from actors.build_gate.actor import plan as gate_plan
from actors.jobs import JobContext, ShipInfo
from harness.crash import assert_crash_safe, run_actor
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.clock import FakeClock
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore

DONE_SITE = {GATE: {"FAB_MATS": (60, 60), "ADVANCED_CIRCUITRY": (10, 10)}}


async def run(server, state: BuildGateState, store: StateStore | None = None, cache=priced_cache):
    store = store or StateStore.in_memory()
    final, _ = await run_actor(server, store, state, cache=cache)
    return final, store


async def test_buys_every_material_at_its_seller_and_completes_the_gate():
    server = gate_world()
    final, store = await run(server, build())
    assert final.status is Status.DONE, final.last_error
    snap = server.snapshot()
    assert final.complete and snap["construction"] == DONE_SITE
    assert (final.acquired, final.supplied, final.left) == (46, 46, 0) and final.spent == 40 * 100 + 6 * 500
    assert snap["cargo"]["SHIP-1"] == [] and server.calls.count(SUPPLY) == 2
    ledger = SqlFetchCache(store.engine).reader.ledger()
    assert {(e.good, e.waypoint) for e in ledger if e.kind == "PURCHASE" and e.good != "FUEL"} == {
        ("FAB_MATS", F53), ("ADVANCED_CIRCUITRY", D44)}
    assert {e.actor_id for e in ledger if e.kind == "PURCHASE"} == {final.actor_id}  # counted for BuildGate


async def test_two_ships_buy_side_by_side_and_split_a_material_by_hold():
    server = gate_world(fab=(100, 0), ships=2)
    final, _ = await run(server, build(buyers=["SHIP-2"]))
    assert final.status is Status.DONE, final.last_error
    assert server.snapshot()["construction"][GATE] == {"FAB_MATS": (100, 100), "ADVANCED_CIRCUITRY": (10, 10)}
    assert final.spawned_batches >= 3 and set(final.last_batch) == {"SHIP-1", "SHIP-2"}


async def test_a_climbing_price_stops_buying_at_the_limit_until_it_comes_down():
    server = gate_world(circuits=(16, 4), circuit_step=200, circuit_drift=-100)
    state = build(max_unit_price={"ADVANCED_CIRCUITRY": 900}, price_max_age=timedelta(minutes=20))
    final, store = await run(server, state)
    assert final.status is Status.DONE, final.last_error
    assert server.snapshot()["construction"][GATE]["ADVANCED_CIRCUITRY"] == (16, 16)
    paid = [-e.amount // e.units for e in SqlFetchCache(store.engine).reader.ledger(limit=None)
            if e.good == "ADVANCED_CIRCUITRY"]
    assert max(paid) <= 900 and len(paid) >= 4  # 500, 700, 900, then only once it fell again


def ctx_for(store: StateStore, server) -> StepContext:
    return StepContext(None, server.clock, cache=priced_cache(store))


def planned(**kwargs) -> BuildGateState:
    """A state as setup leaves it, about to plan a round: both materials still needed, the sellers known."""
    state = build(**kwargs)
    state.gate, state.marketplaces = GATE, sorted([F53, D44, GATE])
    state.coords = {F53: (20, 0), D44: (0, 20), GATE: (20, 20)}
    state.sells = {F53: {"FAB_MATS": "EXPORT"}, D44: {"ADVANCED_CIRCUITRY": "EXPORT"}}
    state.holds = {ship: 40 for ship in state.all_ships()}
    state.remaining = {"FAB_MATS": 40, "ADVANCED_CIRCUITRY": 6}
    return state


def test_the_budget_is_capped_at_max_spend():
    server, store = gate_world(), StateStore.in_memory()
    state = planned(max_spend=2_000, buyers=["SHIP-2"])
    state.credits = 12_000  # 2,000 to spend: FAB_MATS at 125 (100 x the margin) -> 16 units, nothing left after
    [batch] = plan_batches(state, ctx_for(store, server))
    assert (batch.good, batch.units, batch.stop_above, batch.market) == ("FAB_MATS", 16, 125, F53)
    assert "needs 625/unit" in state.waiting["ADVANCED_CIRCUITRY"] and state.borrow_wanted == 0
    state.credits, state.committed, state.max_spend = 30_000, 19_000, 20_000  # running batches may still spend 19,000
    [batch] = plan_batches(state, ctx_for(store, server))
    assert batch.units == 8


def test_prices_above_the_limit_or_unknown_wait():
    assert unit_budget(build(max_unit_price=900), "X", 1000) == \
        "X costs 1000, above max_unit_price 900: waiting for a lower price"
    waiting = build(max_unit_price=900)
    waiting.waiting = {"X": "X costs 1000, above max_unit_price 900: waiting for a lower price"}
    assert waiting.parked() == "waiting: X costs 1000, above max_unit_price 900: waiting for a lower price"
    assert unit_budget(build(max_unit_price=900), "X", 800) == 900  # capped by the limit
    assert unit_budget(build(max_unit_price=900), "X", 400) == 500  # known price x the margin
    assert unit_budget(build(max_unit_price=900), "X", None) == 900
    assert "no known price" in unit_budget(build(), "X", None)
    server = gate_world()
    state = planned(credits=100_000)
    state.sells[F53] = {}  # nobody sells FAB_MATS
    assert plan_batches(state, StepContext(None, server.clock)) == []  # no cache: no known price, no limit
    assert state.waiting["FAB_MATS"] == "no market in X1-TEST sells FAB_MATS"
    assert "no known price for ADVANCED_CIRCUITRY" in state.waiting["ADVANCED_CIRCUITRY"]
    state.max_unit_price = {"ADVANCED_CIRCUITRY": 800}
    [batch] = plan_batches(state, StepContext(None, server.clock))  # the limit is the budget: bought at the nearest
    assert (batch.good, batch.market, batch.units, batch.stop_above) == ("ADVANCED_CIRCUITRY", D44, 6, 800)


def test_with_too_few_ships_it_asks_to_borrow_and_takes_only_what_it_asked():
    server, store = gate_world(), StateStore.in_memory()
    state = planned(ship=None, borrow=2, credits=100_000)
    assert plan_batches(state, ctx_for(store, server)) == [] and state.borrow_wanted == 2
    assert state.ship_request().count == 2 and state.ship_request().system == "X1-TEST"
    assert state.offer_ships(["SHIP-7", "SHIP-8", "SHIP-9"]) == ["SHIP-7", "SHIP-8"]
    assert state.ship_request() is None and state.claims() == {f"construction:{GATE}"}
    state.borrowed, state.offered = ["SHIP-7", "SHIP-8"], []
    assert state.claims() == {ship_lease("SHIP-7"), ship_lease("SHIP-8"), f"construction:{GATE}"}


async def test_without_ships_or_loans_it_fails():
    final, _ = await run(gate_world(), build(ship=None, borrow=0))
    assert final.status is Status.FAILED and "no ship left" in final.last_error


async def test_build_gate_is_crash_safe():
    report = await assert_crash_safe(lambda: gate_world(fab=(60, 40)), lambda: build(), cache=priced_cache)
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 15


async def test_build_gate_under_a_budget_is_crash_safe():
    """Its buyers ask the budget (GATE claims) per lot; the claims are gone when it ends, crashes included."""
    report = await assert_crash_safe(lambda: gate_world(fab=(60, 40)), lambda: build(), cache=priced_cache,
                                     with_budget=True)
    assert report.scenarios == report.expected_scenarios


def ship_info(symbol: str = "SHIP-1", cargo: int = 40) -> ShipInfo:
    return ShipInfo(symbol=symbol, role="HAULER", frame="FRAME_SHUTTLE", system="X1-TEST", waypoint="X1-TEST-A1",
                    nav_status="DOCKED", cargo_capacity=cargo)


async def test_the_gate_job_supplies_until_complete_then_declines():
    server, store = gate_world(), StateStore.in_memory()
    cache = priced_cache(store)
    context = JobContext(now=server.clock.now(), cache=cache)
    params = {"max_spend": 10_000, "max_unit_price": {"FAB_MATS": 200}, "borrow": 0, "time_value": None}
    state = gate_job(ship_info(), params, context)
    assert (state.ship, state.system, state.max_spend, state.limit("FAB_MATS"), state.time_value) == (
        "SHIP-1", "X1-TEST", 10_000, 200, None)
    assert gate_job(ship_info(cargo=0), params, context) is None
    assert gate_job(ship_info(), {**params, "buyers": ["SHIP-1"]}, context) is None
    running = JobContext(now=server.clock.now(), cache=cache, running_states=lambda: [state])
    assert gate_job(ship_info("SHIP-2"), params, running) is None  # one BuildGate at a time
    final, _ = await run(server, state, store)
    assert final.status is Status.DONE and final.phase is GatePhase.TERMINATED
    assert gate_job(ship_info(), params, context) is None  # the cache shows the gate complete
    assert gate_job(ship_info(), {}, context) is None  # its gate found from the cached waypoints


async def test_a_ship_that_joins_while_a_batch_runs_is_read_at_once():
    # After a Spawn(wait="any") every step waits for a batch to finish unless busy_until is due: a lent ship that
    # joined must not idle until then.
    clock = FakeClock()
    state = build(holds={"SHIP-1": 40}, borrowed=["SHIP-5"], wait_any=True)
    ctx = SimpleNamespace(clock=clock, supervisor=None)
    assert await gate_plan(state, ctx) is GatePhase.HOLD and state.busy_until == clock.now()


def test_with_no_ship_it_borrows_for_what_the_price_limit_lets_it_buy():
    """It once asked for none when the limit allowed only part of the need, so a borrow-only gate bought nothing."""
    server, store = gate_world(), StateStore.in_memory()
    state = planned(ship=None, borrow=2, credits=100_000)
    state.remaining, state.holds = {"FAB_MATS": 1600, "ADVANCED_CIRCUITRY": 0}, {}
    ctx = ctx_for(store, server)
    assert plan_batches(state, ctx) == [] and "after 50 more units" in state.waiting["FAB_MATS"]
    assert state.borrow_wanted == 2


def test_it_sends_only_as_many_buyers_as_the_price_limit_lets_buy():
    server, store = gate_world(), StateStore.in_memory()
    state = planned(credits=100_000, buyers=["SHIP-2", "SHIP-3"])
    state.remaining = {"FAB_MATS": 120, "ADVANCED_CIRCUITRY": 0}
    batches = plan_batches(state, ctx_for(store, server))  # 100 a unit, the limit 125, 10 a lot, +5 % a lot
    assert [b.units for b in batches] == [40, 10]  # five lots (100 .. 122) stay under 125; the third ship stays home
    assert "after 50 more units" in state.waiting["FAB_MATS"] and state.borrow_wanted == 0
    state.sampled = {"FAB_MATS": 30}  # a running batch will still buy 30 of them
    assert [b.units for b in plan_batches(state, ctx_for(store, server))] == [20]


def test_the_step_is_measured_from_our_own_recent_purchases():
    from datetime import datetime, timezone

    from actors.supply import observed_step
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    lots = [(0, 28, 2003), (1, 28, 2203), (2, 12, 2423), (60, 28, 2500)]  # the last pair is an hour apart
    ledger = [SimpleNamespace(at=t0 + timedelta(minutes=m), kind="PURCHASE", waypoint=F53, good="FAB_MATS",
                              units=units, amount=-units * price) for m, units, price in reversed(lots)]
    reader = SimpleNamespace(ledger=lambda since, limit: ledger)
    assert round(observed_step(reader, F53, "FAB_MATS", 28, t0), 3) == 0.1  # +10 % a 28-unit lot
    assert observed_step(None, F53, "FAB_MATS", 28, t0) == 0.05


async def test_a_buyer_sells_the_foreign_cargo_aboard_before_its_first_lot():
    server = gate_world(fab=(10, 0), circuits=(0, 0))
    server.add_good(A1, "IRON_ORE", "IMPORT", price=30, volume=40)
    server.ships["SHIP-1"].cargo = {"IRON_ORE": 25}
    final, _ = await run(server, build(), cache=lambda store: seed(SqlFetchCache(store.engine), server))
    assert final.status is Status.DONE, final.last_error
    assert "IRON_ORE" not in str(server.snapshot()["cargo"]["SHIP-1"]) and final.complete
    assert any(call.endswith("/sell") for call in server.calls)


def test_the_free_buyer_goes_to_the_material_that_has_risen_least_since_its_first_price():
    server, store = gate_world(), StateStore.in_memory()
    state = planned(credits=100_000)
    state.base_prices = {"FAB_MATS": 50, "ADVANCED_CIRCUITRY": 500}  # FAB_MATS now costs twice its base
    [batch] = plan_batches(state, ctx_for(store, server))
    assert batch.good == "ADVANCED_CIRCUITRY"
    state.base_prices = {"FAB_MATS": 100, "ADVANCED_CIRCUITRY": 250}
    [batch] = plan_batches(state, ctx_for(store, server))
    assert batch.good == "FAB_MATS"


def test_the_base_price_is_the_first_one_read_and_is_kept():
    server, store = gate_world(), StateStore.in_memory()
    state = planned(credits=100_000)
    plan_batches(state, ctx_for(store, server))
    assert state.base_prices == {"FAB_MATS": 100, "ADVANCED_CIRCUITRY": 500}
