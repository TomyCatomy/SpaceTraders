"""A contract's trips are valued at its `time_value`: plumbed into every part, BURN only where it pays."""
import pytest
from support.contract_plan import plan, run, ship_info, sql_cache, travels, world

from actors.contract_plan import CONTRACT_TIME_VALUE, build_suppliers, contract_job
from harness.crash import assert_crash_safe
from harness.fake_server import FakeServer
from models.contracts.contract import ContractOrder
from runtime.state import Status


def modes(server: FakeServer) -> set[str]:
    return {mode for _, _, mode, _ in server.flights}


@pytest.mark.parametrize("time_value", [None, 0.5, CONTRACT_TIME_VALUE])
def test_build_suppliers_passes_the_time_value_into_every_part(time_value):
    state = plan(buyers=["BUY-1"], time_value=time_value)
    state.deliveries = [ContractOrder(tradeSymbol=g, destinationSymbol="X1-TEST-D4", unitsRequired=10,
                                      unitsFulfilled=0) for g in ("IRON_ORE", "COPPER_ORE")]
    state.sellers = {"IRON_ORE": "X1-TEST-S1", "COPPER_ORE": "X1-TEST-S2"}
    suppliers = build_suppliers(state)
    assert all(s.time_value == time_value for s in suppliers)
    trips = [t for s in suppliers for t in travels(s)]
    assert len(trips) == 8 and all(t.time_value == time_value for t in trips)
    assert all(s.terminate.time_value == time_value for s in suppliers)


def test_jobs_read_the_time_value_from_params():
    assert plan().time_value == CONTRACT_TIME_VALUE == 20.0
    assert contract_job(ship_info(), {}).time_value == CONTRACT_TIME_VALUE
    assert contract_job(ship_info(), {"time_value": 5}).time_value == 5.0
    assert contract_job(ship_info(), {"time_value": None}).time_value is None


async def test_a_worthless_time_cruises_although_burn_is_allowed():
    server = world(units=60)
    final = await run(server, plan(contract_id="C1", buyers=["BUY-1"], time_value=0.0))
    assert final.status is Status.DONE, final.last_error
    assert final.burn and server.flights and modes(server) == {"CRUISE"}  # buying, delivering, init/reset trips


async def test_the_default_time_value_still_burns():
    server = world(units=60)
    final = await run(server, plan(contract_id="C1", buyers=["BUY-1"]))
    assert final.status is Status.DONE, final.last_error
    assert modes(server) == {"BURN"}


async def test_a_cruising_contract_is_crash_safe():
    await assert_crash_safe(lambda: world(units=60), lambda: plan(contract_id="C1", time_value=0.0), cache=sql_cache)
