"""A contract's trips fly BURN hops by default (`burn`), and CRUISE with `burn=False`."""
import pytest
from support.contract_plan import plan, run, ship_info, travels, world

from actors.contract_plan import build_suppliers, contract_job
from harness.fake_server import FakeServer
from models.contracts.contract import ContractOrder
from runtime.state import Status


def modes(server: FakeServer) -> set[str]:
    """The flight modes the server saw ships fly in."""
    return {mode for _, _, mode, _ in server.flights}


async def test_contract_trips_burn_by_default():
    server = world(units=60)
    final = await run(server, plan(contract_id="C1", buyers=["BUY-1"]))
    assert final.status is Status.DONE, final.last_error
    assert {ship for ship, _, _, _ in server.flights} == {"SHIP-1", "BUY-1"}
    assert modes(server) == {"BURN"}  # buying, delivering, init/reset trips: every flight


async def test_burn_false_keeps_the_contract_cruising():
    server = world(units=60)
    final = await run(server, plan(contract_id="C1", buyers=["BUY-1"], burn=False))
    assert final.status is Status.DONE, final.last_error
    assert server.flights and modes(server) == {"CRUISE"}
    assert not any(call.endswith("/nav") for call in server.calls)  # never left CRUISE


@pytest.mark.parametrize("burn", [True, False])
def test_build_suppliers_passes_the_switch_into_every_part(burn):
    state = plan(buyers=["BUY-1"], burn=burn)
    state.deliveries = [ContractOrder(tradeSymbol=g, destinationSymbol="X1-TEST-D4", unitsRequired=10,
                                      unitsFulfilled=0) for g in ("IRON_ORE", "COPPER_ORE")]
    state.sellers = {"IRON_ORE": "X1-TEST-S1", "COPPER_ORE": "X1-TEST-S2"}
    suppliers = build_suppliers(state)
    assert all(s.burn is burn for s in suppliers)
    trips = [t for s in suppliers for t in travels(s)]
    assert len(trips) == 8 and all(t.allow_burn is burn for t in trips)  # init and reset of 4 ships
    assert all(s.terminate.burn is burn for s in suppliers)


def test_jobs_read_the_switch_from_params():
    assert contract_job(ship_info(), {}).burn is True
    assert contract_job(ship_info(), {"burn": False}).burn is False
