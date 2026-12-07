import httpx
import pytest

import actors.contract as contract_module
from actors.contract import INFEASIBLE_COOLDOWN, ContractPhase, ContractState, haul_contract_job
from actors.jobs import JOBS, ShipInfo
from actors.navigate import NavigateState
from actors.supply import BuySupplierState
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.leases import LeaseConflict
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

SHIP = "/my/ships/SHIP-1"
WAYPOINTS = "/systems/X1-TEST/waypoints"
CONTRACT = "/my/contracts/C1"


def travel_calls(dest: str, ship: str = SHIP, start_docked: bool = True) -> list[str]:
    """
    What a direct TravelTo trip asks: read ship and waypoints, the destination's market (it sells fuel, so the escape
    reserve is 0), (orbit), navigate, dock.
    """
    return ["GET " + ship, "GET " + WAYPOINTS, f"GET {WAYPOINTS}/{dest}/market",
            *(["POST " + ship + "/orbit"] if start_docked else []),
            "POST " + ship + "/navigate", "POST " + ship + "/dock"]


def world(units: int = 30, accepted: bool = True, price_step: int = 0, credits: int = 100_000,
          cargo: dict[str, int] | None = None, suppliers: int = 0) -> FakeServer:
    """
    A1 (start) -- S1 (30, 0) exports IRON_ORE at 40, 15 per transaction -- D4 (60, 0) wants it (imports it).
    S2 (0, 50) exchanges IRON_ORE at 30. Every waypoint sells fuel; the hauler SHIP-1 takes 40 units, and
    `suppliers` supplier ships SUP-1, SUP-2, ... wait at A1 with 40-unit holds.
    """
    server = FakeServer(credits=credits)
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-S1", 30, 0)
    server.add_waypoint("X1-TEST-S2", 0, 50)
    server.add_waypoint("X1-TEST-D4", 60, 0)
    server.add_good("X1-TEST-S1", "IRON_ORE", "EXPORT", price=40, volume=15, price_step=price_step)
    server.add_good("X1-TEST-S2", "IRON_ORE", "EXCHANGE", price=30, volume=15, price_step=price_step)
    server.add_good("X1-TEST-D4", "IRON_ORE", "IMPORT", price=90, volume=15)
    server.add_good("X1-TEST-S2", "GOLD_ORE", "IMPORT", price=90, volume=15)
    server.add_ship("SHIP-1", "X1-TEST-A1")
    server.ships["SHIP-1"].cargo = dict(cargo or {})
    for n in range(1, suppliers + 1):
        server.add_ship(f"SUP-{n}", "X1-TEST-A1")
    server.contract("C1", ("IRON_ORE", "X1-TEST-D4", units), accepted=accepted)
    return server


@pytest.fixture(autouse=True)
def forget_infeasible():
    contract_module._INFEASIBLE.clear()
    yield
    contract_module._INFEASIBLE.clear()


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


def buyer(pickup: str = "X1-TEST-S1", ship: str | None = None, **kwargs) -> BuySupplierState:
    return BuySupplierState(good="IRON_ORE", pickup=pickup, ship=ship, **kwargs)


def order(*suppliers: BuySupplierState, **kwargs) -> ContractState:
    return ContractState(ship="SHIP-1", contract_id="C1", suppliers=list(suppliers or [buyer()]), **kwargs)


async def run(server: FakeServer, state: ContractState) -> ContractState:
    final, calls = await run_actor(server, StateStore.in_memory(), state)
    assert calls == len(server.calls)
    return final


# --- hand-off suppliers: the hauler's ship buys -------------------------------------------------------------------

async def test_hand_off_supplier_buys_into_the_hauler_and_it_delivers():
    server = world()
    final = await run(server, order())
    assert final.status is Status.DONE, final.last_error
    assert server.calls == [
        "GET " + SHIP, "GET " + CONTRACT,
        "GET " + SHIP, *travel_calls("X1-TEST-S1"), "GET " + SHIP, f"GET {WAYPOINTS}/X1-TEST-S1/market",
        "POST " + SHIP + "/purchase", "POST " + SHIP + "/purchase",  # 15 + 15: the trade volume limit
        *travel_calls("X1-TEST-D4"), "POST " + CONTRACT + "/deliver", "POST " + CONTRACT + "/fulfill"]
    assert (final.handed_off, final.transferred, final.delivered, final.earned) == (30, 0, 30, 5_000)
    assert final.supply[0].received == 30 and final.supply[0].batches == 0
    snap = server.snapshot()
    assert snap["credits"] == 100_000 - 30 * 40 + 5_000
    assert snap["contracts"] == {"C1": (True, True, [30])}
    assert snap["cargo"] == {"SHIP-1": []}
    assert snap["ships"]["SHIP-1"][:2] == ("DOCKED", "X1-TEST-D4")


async def test_several_rounds_when_the_hold_is_smaller_than_the_order():
    server = world(units=100, price_step=1)
    final = await run(server, order())
    assert final.status is Status.DONE, final.last_error
    purchases = [c for c in server.calls if c.endswith("/purchase")]
    assert len(purchases) == 3 + 3 + 2  # rounds of 40, 40, 20 units, at most 15 per purchase
    assert server.calls.count("POST " + CONTRACT + "/deliver") == 3
    assert final.handed_off == final.delivered == 100
    assert server.snapshot()["contracts"]["C1"] == (True, True, [100])


async def test_uses_the_cargo_already_on_board():
    server = world(cargo={"IRON_ORE": 12, "FOOD": 8})
    final = await run(server, order())
    assert final.status is Status.DONE, final.last_error
    assert final.handed_off == 18 and final.delivered == 30
    assert server.snapshot()["cargo"] == {"SHIP-1": [("FOOD", 8)]}  # other cargo is left alone


async def test_delivers_without_any_supplier_work_when_the_goods_are_on_board():
    server = world(cargo={"IRON_ORE": 30})
    final = await run(server, order())
    assert final.status is Status.DONE, final.last_error
    assert server.calls == ["GET " + SHIP, "GET " + CONTRACT, *travel_calls("X1-TEST-D4"),
                            "POST " + CONTRACT + "/deliver", "POST " + CONTRACT + "/fulfill"]


async def test_the_first_hand_off_supplier_in_the_list_is_used():
    server = world()
    final = await run(server, order(buyer("X1-TEST-S2"), buyer("X1-TEST-S1")))
    assert final.status is Status.DONE, final.last_error
    assert server.snapshot()["credits"] == 100_000 - 30 * 30 + 5_000
    assert [slot.received for slot in final.supply] == [30, 0]


async def test_a_failing_supplier_is_dropped_and_the_next_one_is_used():
    server = world()
    final = await run(server, order(buyer("X1-TEST-S1", max_unit_price=39), buyer("X1-TEST-S2")))
    assert final.status is Status.DONE, final.last_error
    assert "above the limit 39" in final.supply[0].dropped and final.supply[1].dropped is None
    assert [slot.received for slot in final.supply] == [0, 30]


# --- own-ship suppliers: separate ships, then a transfer -------------------------------------------------------------

async def test_own_ship_supplier_fills_its_hold_and_transfers_to_the_hauler():
    server = world(suppliers=1)
    final = await run(server, order(buyer(ship="SUP-1")))
    assert final.status is Status.DONE, final.last_error
    sup = "/my/ships/SUP-1"
    assert server.calls.count(f"POST {sup}/purchase") == 2
    assert not any(c == f"POST {SHIP}/purchase" for c in server.calls)  # the hauler buys nothing
    transfer = server.calls.index(f"POST {sup}/transfer")
    assert server.calls[transfer - 1] == "GET " + sup  # the supplier ship is read before every transfer
    assert server.calls[-2:] == ["POST " + CONTRACT + "/deliver", "POST " + CONTRACT + "/fulfill"]
    assert (final.transferred, final.handed_off, final.delivered) == (30, 0, 30)
    assert final.supply[0].batches == 1 and final.supply[0].received == 30
    snap = server.snapshot()
    assert snap["contracts"] == {"C1": (True, True, [30])}
    assert snap["cargo"] == {"SHIP-1": [], "SUP-1": []}
    assert snap["ships"]["SUP-1"][:2] == ("DOCKED", "X1-TEST-S1")  # left at its pickup point


async def test_own_ship_suppliers_share_the_work():
    server = world(units=60, suppliers=2)
    final = await run(server, order(buyer("X1-TEST-S1", ship="SUP-1"), buyer("X1-TEST-S2", ship="SUP-2")))
    assert final.status is Status.DONE, final.last_error
    assert [slot.received for slot in final.supply] == [30, 30]
    assert server.calls.count("POST " + CONTRACT + "/deliver") == 2  # the hauler's hold takes 40 at a time
    snap = server.snapshot()
    assert snap["contracts"]["C1"] == (True, True, [60])
    assert snap["credits"] == 100_000 - 30 * 40 - 30 * 30 + 5_000
    assert snap["cargo"] == {"SHIP-1": [], "SUP-1": [], "SUP-2": []}


async def test_supplier_batches_repeat_when_its_hold_is_smaller_than_the_order():
    server = world(units=50, suppliers=1)
    server.ships["SUP-1"].cargo_capacity = 20
    final = await run(server, order(buyer(ship="SUP-1")))
    assert final.status is Status.DONE, final.last_error
    assert final.supply[0].batches == 3 and final.supply[0].received == 50  # 20 + 20 + 10
    assert server.snapshot()["contracts"]["C1"] == (True, True, [50])


async def test_hauler_meets_a_supplier_ship_in_orbit_in_orbit():
    server = world(units=20, suppliers=1)
    supplier = server.ships["SUP-1"]
    supplier.location = supplier.origin = supplier.destination = "X1-TEST-S1"
    supplier.status, supplier.cargo = "IN_ORBIT", {"IRON_ORE": 25}
    final = await run(server, order(buyer(ship="SUP-1")))
    assert final.status is Status.DONE, final.last_error
    assert not any(c.endswith("/purchase") for c in server.calls)  # it already held enough
    assert "POST /my/ships/SUP-1/dock" not in server.calls  # the hauler orbits to match it instead
    transfer = server.calls.index("POST /my/ships/SUP-1/transfer")
    assert server.calls[transfer - 2:transfer] == ["POST " + SHIP + "/navigate", "GET /my/ships/SUP-1"]
    assert server.snapshot()["cargo"]["SUP-1"] == [("IRON_ORE", 5)]  # only what the contract needed


async def test_failed_own_ship_supplier_falls_back_to_a_hand_off_supplier():
    server = world(suppliers=1)
    final = await run(server, order(buyer("X1-TEST-D4", ship="SUP-1"), buyer("X1-TEST-S1")))
    assert final.status is Status.DONE, final.last_error
    assert "IRON_ORE is not for sale at X1-TEST-D4" in final.supply[0].dropped
    assert final.handed_off == 30 and final.transferred == 0


# --- failures --------------------------------------------------------------------------------------------------------

async def test_no_supplier_left_fails_the_contract():
    server = world()
    final = await run(server, order(buyer("X1-TEST-D4")))
    assert final.status is Status.FAILED and final.failed_permanently
    assert "ContractError" in final.last_error and "no supplier left for IRON_ORE" in final.last_error
    assert "not for sale at X1-TEST-D4" in final.last_error
    assert server.snapshot()["contracts"]["C1"] == (True, False, [0])


async def test_a_good_without_a_supplier_fails_before_any_work():
    server = world()
    final = await run(server, order(BuySupplierState(good="GOLD_ORE", pickup="X1-TEST-S2")))
    assert final.status is Status.FAILED and "no supplier left for IRON_ORE" in final.last_error
    assert server.calls == ["GET " + SHIP, "GET " + CONTRACT]


async def test_a_contract_that_is_not_accepted_is_refused():
    server = world(accepted=False)
    final = await run(server, order())
    assert final.status is Status.FAILED and "is not accepted" in final.last_error
    assert server.calls == ["GET " + SHIP, "GET " + CONTRACT]


async def test_other_contract_types_are_refused():
    server = world()
    server.contracts["C1"].type = "TRANSPORT"
    final = await run(server, order())
    assert final.status is Status.FAILED and "only PROCUREMENT" in final.last_error


async def test_hold_full_of_other_goods_fails():
    server = world(cargo={"FOOD": 40})
    final = await run(server, order())
    assert final.status is Status.FAILED and "hold is full" in final.last_error


async def test_fulfilled_contract_is_done_after_reading_it():
    server = world()
    server.contracts["C1"].fulfilled = True
    final = await run(server, order())
    assert final.status is Status.DONE
    assert server.calls == ["GET " + SHIP, "GET " + CONTRACT]


def test_supplier_ships_are_checked():
    with pytest.raises(ValueError, match="cannot also be a supplier ship"):
        order(buyer(ship="SHIP-1"))
    with pytest.raises(ValueError, match="must differ"):
        order(buyer(ship="SUP-1"), buyer("X1-TEST-S2", ship="SUP-1"))


def test_state_round_trips_with_its_suppliers():
    state = order(buyer(ship="SUP-1", max_unit_price=50), buyer("X1-TEST-S2"))
    loaded = ContractState.model_validate_json(state.model_dump_json())
    assert loaded.suppliers == state.suppliers and loaded.supply == state.supply
    assert isinstance(loaded.suppliers[0], BuySupplierState) and loaded.suppliers[0].max_unit_price == 50


# --- crash safety --------------------------------------------------------------------------------------------------


async def test_resume_after_a_lost_transfer_response_does_not_transfer_again():
    server, store = world(units=20, suppliers=1), StateStore.in_memory()
    supplier = server.ships["SUP-1"]
    supplier.location = supplier.origin = supplier.destination = "X1-TEST-S1"
    server.ships["SHIP-1"].location = "X1-TEST-S1"
    # The transfer was applied (20 units moved) but the process died before saving it.
    server.ships["SHIP-1"].cargo = {"IRON_ORE": 20}
    state = order(buyer(ship="SUP-1"), phase=ContractPhase.TRANSFER, pending=0, checked=0, system="X1-TEST",
                  location="X1-TEST-S1", nav_status="DOCKED", cargo_capacity=40, accepted=True)
    state.deliveries = (await make_api(server.transport()).contracts.get_contract("C1")).terms.deliver
    state.supply[0].stock, state.supply[0].location, state.supply[0].nav_status = 20, "X1-TEST-S1", "DOCKED"
    server.calls.clear()
    store.save(state)
    final, _ = await run_actor(server, store, actor_id=state.actor_id)
    assert final.status is Status.DONE, final.last_error
    assert not any(c.endswith("/transfer") for c in server.calls)
    assert server.snapshot()["contracts"]["C1"] == (True, True, [20])


@pytest.mark.parametrize("units,price_step", [(30, 0), (60, 1)])
async def test_hand_off_contract_is_crash_safe(units, price_step):
    report = await assert_crash_safe(lambda: world(units=units, price_step=price_step), lambda: order())
    assert report.scenarios == 2 * report.reference_calls > 20


async def test_own_ship_contract_is_crash_safe():
    report = await assert_crash_safe(lambda: world(units=50, suppliers=1), lambda: order(buyer(ship="SUP-1")))
    assert report.scenarios == 2 * report.reference_calls > 20


async def test_contract_with_two_supplier_ships_is_crash_safe():
    def make_world() -> FakeServer:
        server = world(units=60, suppliers=2)
        server.ships["SUP-1"].cargo = {"IRON_ORE": 4}
        return server
    await assert_crash_safe(make_world, lambda: order(buyer("X1-TEST-S1", ship="SUP-1"),
                                                      buyer("X1-TEST-S2", ship="SUP-2")))


async def test_contract_is_crash_safe_with_the_cache():
    await assert_crash_safe(lambda: world(units=50, suppliers=1),
                            lambda: order(buyer(ship="SUP-1"), buyer("X1-TEST-S2")), cache=sql_cache)


# --- leases and the fake server ------------------------------------------------------------------------------------


async def test_contract_holds_its_ships_and_its_contract():
    server, store = world(suppliers=1), StateStore.in_memory()
    server.add_ship("SHIP-2", "X1-TEST-A1")
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        work = order(buyer(ship="SUP-1"))
        supervisor.add(work)
        with pytest.raises(LeaseConflict):
            supervisor.add(NavigateState(ship="SHIP-1", dest="X1-TEST-D4"))
        with pytest.raises(LeaseConflict):
            supervisor.add(NavigateState(ship="SUP-1", dest="X1-TEST-D4"))  # held between batches too
        with pytest.raises(LeaseConflict):
            supervisor.add(ContractState(ship="SHIP-2", contract_id="C1", suppliers=[buyer()]))
        assert (await supervisor.wait(work.actor_id)).status is Status.DONE


async def test_fake_transfer_rules():
    server = world(suppliers=1)
    server.ships["SUP-1"].cargo = {"IRON_ORE": 10}
    game = make_api(server.transport())

    async def refused(**kwargs) -> int:
        args = {"ship_symbol": "SUP-1", "trade_symbol": "IRON_ORE", "units": 5, "to_ship": "SHIP-1", **kwargs}
        with pytest.raises(httpx.HTTPStatusError) as error:
            await game.fleet.transfer(**args)
        return error.value.response.json()["error"]["code"]

    assert await refused(units=11) == 4219
    assert await refused(to_ship="SUP-1") == 4233
    server.ships["SHIP-1"].status = "IN_ORBIT"
    assert await refused() == 4271
    server.ships["SHIP-1"].status, server.ships["SHIP-1"].location = "DOCKED", "X1-TEST-S1"
    assert await refused() == 4234
    server.ships["SHIP-1"].location = "X1-TEST-A1"
    server.ships["SHIP-1"].cargo = {"FOOD": 38}
    assert await refused() == 4217
    server.ships["SHIP-1"].cargo = {}
    result = await game.fleet.transfer("SUP-1", "IRON_ORE", 6, "SHIP-1")
    assert result.cargo.units == 4 and result.targetCargo.units == 6


# --- the contract job ------------------------------------------------------------------------------------------------


def ship_info(symbol: str = "SHIP-1", cargo_capacity: int = 40) -> ShipInfo:
    return ShipInfo(symbol=symbol, role="COMMAND", frame="FRAME_FRIGATE", system="X1-TEST", waypoint="X1-TEST-A1",
                    nav_status="DOCKED", cargo_capacity=cargo_capacity)


SUPPLIERS = [{"kind": "buy_supply", "good": "IRON_ORE", "pickup": "X1-TEST-S1", "ship": "SUP-1"},
             {"kind": "buy_supply", "good": "IRON_ORE", "pickup": "X1-TEST-S2", "max_unit_price": 60}]


def test_haul_contract_job_is_registered_and_needs_a_contract_suppliers_and_a_hold():
    assert JOBS.get("haul_contract").factory is haul_contract_job
    params = {"contract_id": "C1", "suppliers": SUPPLIERS}
    assert haul_contract_job(ship_info(cargo_capacity=0), params) is None
    assert haul_contract_job(ship_info(), {"suppliers": SUPPLIERS}) is None
    assert haul_contract_job(ship_info(), {"contract_id": "C1"}) is None
    assert haul_contract_job(ship_info("SUP-1"), params) is None  # a supplier ship is not the hauler
    job = haul_contract_job(ship_info(), params)
    assert (job.ship, job.contract_id) == ("SHIP-1", "C1")
    assert [type(s) for s in job.suppliers] == [BuySupplierState, BuySupplierState]
    assert job.suppliers[1].max_unit_price == 60
    assert {"ship:SHIP-1", "ship:SUP-1", "contract:C1"} <= job.tree_claims()


async def test_haul_contract_job_declines_for_a_while_after_an_infeasible_contract():
    server = world()
    params = {"contract_id": "C1", "suppliers": [{"kind": "buy_supply", "good": "IRON_ORE", "pickup": "X1-TEST-D4"}]}
    final = await run(server, haul_contract_job(ship_info(), params))
    assert final.status is Status.FAILED and "no supplier left" in final.last_error
    assert haul_contract_job(ship_info("SHIP-2"), params) is None
    assert haul_contract_job(ship_info(), {**params, "contract_id": "OTHER"}) is not None
    server.clock.advance(INFEASIBLE_COOLDOWN.total_seconds())
    assert haul_contract_job(ship_info(), params) is not None
