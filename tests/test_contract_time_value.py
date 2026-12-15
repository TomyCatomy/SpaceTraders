"""A contract's trips are valued at its `time_value`: plumbed into every part, BURN only where it pays."""
import pytest
from support.contract_plan import ASTEROID, plan, run, ship_info, sql_cache, travels, world

from actors.contract_plan import CONTRACT_TIME_VALUE, build_suppliers, contract_job
from actors.jobs import JOBS, JobContext
from harness.crash import assert_crash_safe
from harness.fake_server import FakeServer
from models.contracts.contract import ContractOrder
from runtime.state import Status


def modes(server: FakeServer) -> set[str]:
    return {mode for _, _, mode, _ in server.flights}


def mined_world() -> FakeServer:
    server = world(good="COPPER_ORE", units=20)
    server.add_ship("HAUL-1", "X1-TEST-A1")
    return server


@pytest.mark.parametrize("time_value", [None, 0.5, CONTRACT_TIME_VALUE])
def test_build_suppliers_passes_the_time_value_into_every_part(time_value):
    state = plan(buyers=["BUY-1"], miners=["MINER-1"], haulers=["HAUL-1"], time_value=time_value)
    state.deliveries = [ContractOrder(tradeSymbol=g, destinationSymbol="X1-TEST-D4", unitsRequired=10,
                                      unitsFulfilled=0) for g in ("IRON_ORE", "COPPER_ORE")]
    state.sellers, state.mines = {"IRON_ORE": "X1-TEST-S1"}, {"COPPER_ORE": ASTEROID}
    suppliers = build_suppliers(state)
    assert all(s.time_value == time_value for s in suppliers)
    trips = [t for s in suppliers for t in travels(s)]
    assert len(trips) == 8 and all(t.time_value == time_value for t in trips)
    mined = suppliers[-1].steps[0][0]
    assert mined.task.time_value == time_value and mined.terminate.time_value == time_value
    assert suppliers[0].terminate.time_value == time_value


def test_jobs_read_the_time_value_from_params():
    assert plan().time_value == CONTRACT_TIME_VALUE == 20.0
    assert contract_job(ship_info(), {}).time_value == CONTRACT_TIME_VALUE
    assert contract_job(ship_info(), {"time_value": 5}).time_value == 5.0
    assert contract_job(ship_info(), {"time_value": None}).time_value is None
    laser = ship_info("M1").model_copy(update={"mounts": ["MOUNT_MINING_LASER_I"], "cargo_capacity": 8,
                                               "fuel_capacity": 100})
    hauler = ship_info("H1").model_copy(update={"fuel_capacity": 400})
    context = JobContext(now=FakeServer().clock.now(), idle_ships={"M1": laser, "H1": hauler})
    job = JOBS.get("mine_contract")
    assert job.build(laser, {}, context).time_value == CONTRACT_TIME_VALUE
    assert job.build(laser, {"time_value": 1}, context).time_value == 1.0


async def test_a_worthless_time_cruises_although_burn_is_allowed():
    server = world(units=60)
    final = await run(server, plan(contract_id="C1", buyers=["BUY-1"], time_value=0.0))
    assert final.status is Status.DONE, final.last_error
    assert final.burn and server.flights and modes(server) == {"CRUISE"}  # buying, delivering, init/reset trips


async def test_a_worthless_time_cruises_on_mined_contracts():
    server = mined_world()
    final = await run(server, plan(contract_id="C1", miners=["MINER-1"], haulers=["HAUL-1"], time_value=0.0))
    assert final.status is Status.DONE, final.last_error
    assert {ship for ship, _, _, _ in server.flights} >= {"MINER-1", "HAUL-1"}
    assert modes(server) == {"CRUISE"}  # MineGood, the stand-bys and the drop-off


async def test_the_default_time_value_still_burns():
    server = world(units=60)
    final = await run(server, plan(contract_id="C1", buyers=["BUY-1"]))
    assert final.status is Status.DONE, final.last_error
    assert modes(server) == {"BURN"}


async def test_a_cruising_contract_is_crash_safe():
    await assert_crash_safe(lambda: world(units=60), lambda: plan(contract_id="C1", time_value=0.0), cache=sql_cache)
