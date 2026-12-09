from actors.cyclical import CyclicalState, Prepare
from actors.deliver import DeliverContractState
from actors.sequence import SequenceState
from actors.supply import BuyGoodState, BuyPhase, DirectTradeSupplierState, cut_supply
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.parts import history
from runtime.state import Status
from runtime.store import StateStore

A1, S1, D4 = "X1-TEST-A1", "X1-TEST-S1", "X1-TEST-D4"
BUY = "POST /my/ships/SHIP-1/purchase"


def world(units: int = 30, cargo: dict[str, int] | None = None, credits: int = 100_000) -> FakeServer:
    """A1 (start) -- S1 (30, 0) exports IRON_ORE at 40, 15 per transaction -- D4 (60, 0), where contract C1
    (accepted) wants `units` of it. Every waypoint sells fuel; SHIP-1 (40-unit hold) waits at A1."""
    server = FakeServer(credits=credits)
    server.add_waypoint(A1, 0, 0)
    server.add_waypoint(S1, 30, 0)
    server.add_waypoint(D4, 60, 0)
    server.add_good(S1, "IRON_ORE", "EXPORT", price=40, volume=15)
    server.add_good(D4, "IRON_ORE", "IMPORT", price=90, volume=15)
    server.add_ship("SHIP-1", A1)
    server.ships["SHIP-1"].cargo = dict(cargo or {})
    server.contract("C1", ("IRON_ORE", D4, units), accepted=True)
    return server


def buy(**kwargs) -> BuyGoodState:
    kwargs.setdefault("units", 20)
    return BuyGoodState(ship="SHIP-1", good="IRON_ORE", at=S1, **kwargs)


def trade(units: int = 20, **kwargs) -> DirectTradeSupplierState:
    return DirectTradeSupplierState(good="IRON_ORE", ship="SHIP-1", market=S1, units=units, pipeline=units,
                                    dropoff=DeliverContractState(contract_id="C1", good="IRON_ORE"), **kwargs)


# --- BuyGood ---------------------------------------------------------------------------------------------------------

async def test_buy_good_gets_units_more_in_trade_volume_lots():
    server = world(cargo={"IRON_ORE": 3, "FOOD": 30})
    final, _ = await run_actor(server, StateStore.in_memory(), buy(units=20))
    assert final.status is Status.DONE, final.last_error
    assert server.calls.count(BUY) == 1  # only 7 units of room: as many as fit
    assert (final.start_held, final.held, final.gained) == (3, 10, 7)
    final, _ = await run_actor(world(), StateStore.in_memory(), buy(units=20))
    assert final.gained == 20 and final.bought == 20 and final.spent == 800  # 15 + 5
    assert (final.location, final.nav_status) == (S1, "DOCKED")


async def test_buy_good_refuses_what_is_not_for_sale_or_too_dear():
    final, _ = await run_actor(world(), StateStore.in_memory(), buy(max_unit_price=39))
    assert final.status is Status.FAILED and final.failed_permanently and "above the limit 39" in final.last_error
    final, _ = await run_actor(world(), StateStore.in_memory(), BuyGoodState(ship="SHIP-1", good="GOLD", at=S1,
                                                                              units=5))
    assert final.status is Status.FAILED and "not for sale" in final.last_error
    final, _ = await run_actor(world(cargo={"FOOD": 40}), StateStore.in_memory(), buy())
    assert final.status is Status.FAILED and "hold is full" in final.last_error


async def test_buy_good_stops_with_what_it_has_once_the_price_climbs_past_the_limit():
    server = world()
    server.add_good(S1, "IRON_ORE", "EXPORT", price=40, volume=15, price_step=5)
    final, _ = await run_actor(server, StateStore.in_memory(), buy(units=30, max_unit_price=41))
    assert final.status is Status.DONE, final.last_error
    assert final.gained == 15 and server.calls.count(BUY) == 1  # the first lot moved the price above 41


async def test_buy_good_stops_at_a_lowered_cap():
    state = buy(units=20, phase=BuyPhase.BUY, start_held=0, held=15, cargo_capacity=40, cargo={"IRON_ORE": 15},
                location=S1, nav_status="DOCKED", price=40, trade_volume=15)
    task = SequenceState(ship="SHIP-1", steps=[buy(units=20), DeliverContractState(contract_id="C1", good="IRON_ORE")])
    running = task.model_copy(update={"sub": state, "resume": "DONE_STEP"})
    cycle = CyclicalState(ship="SHIP-1", task=task, sub=running, resume="DONE_TASK")
    cut_state = trade(units=20, sub=cycle, resume="DONE_CYCLE")
    cut_supply(15)(cut_state)
    assert cut_state.units == 15 and cut_state.pipeline == 15
    assert cut_state.sub.sub.sub.units == 15  # the running purchase, down the supplier's cyclical actor
    server = world()
    server.ships["SHIP-1"].location, server.ships["SHIP-1"].cargo = S1, {"IRON_ORE": 15}
    resumed = cut_state.sub.sub.sub.model_copy(update={"phase": BuyPhase.SHIP})
    final, _ = await run_actor(server, StateStore.in_memory(), resumed)
    assert final.status is Status.DONE and BUY not in server.calls  # 15 gained: the new cap


async def test_buy_good_is_crash_safe():
    report = await assert_crash_safe(world, lambda: buy(units=20))
    assert report.scenarios == 2 * report.reference_calls


async def test_direct_trade_runs_one_cyclical_actor_with_the_drop_off_in_its_task():
    store = StateStore.in_memory()
    final, _ = await run_actor(world(units=30), store, trade(units=20, prepare=Prepare.INIT))
    cycle = next(n for n in history(final) if isinstance(n, CyclicalState))
    assert cycle.prepare is Prepare.INIT and cycle.ran_task
    assert [n.kind for n in cycle.task.steps] == ["acquire_buy", "contract_deliver"]


# --- DirectTradeSupplier -----------------------------------------------------------------------------------------

async def test_direct_trade_buys_then_hands_the_ship_to_the_drop_off():
    server = world(units=30)
    final, _ = await run_actor(server, StateStore.in_memory(), trade(units=20))
    assert final.status is Status.DONE, final.last_error
    assert (final.acquired, final.dropped, final.left, final.pipeline, final.spent) == (20, 20, 0, 0, 800)
    assert server.snapshot()["contracts"]["C1"] == (True, False, [20])


async def test_direct_trade_delivers_what_it_already_held_too():
    server = world(units=30, cargo={"IRON_ORE": 5})
    final, _ = await run_actor(server, StateStore.in_memory(), trade(units=20))
    assert (final.acquired, final.dropped) == (20, 25)


async def test_a_zero_cap_does_nothing():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), trade(units=0))
    assert final.status is Status.DONE and server.calls == []


def test_cut_supply_ignores_finished_states_and_higher_caps():
    done = trade(units=20, status=Status.DONE)
    cut_supply(5)(done)
    assert done.units == 20
    running = trade(units=20)
    cut_supply(25)(running)
    assert running.units == 20
    cut_supply(-3)(running)
    assert running.units == 0 and running.pipeline == 0


async def test_direct_trade_is_crash_safe():
    report = await assert_crash_safe(lambda: world(units=30), lambda: trade(units=20))
    assert report.scenarios == 2 * report.reference_calls
