"""A contract's trips fly BURN hops by default (`burn`), and CRUISE with `burn=False`."""
import pytest
from support.contract_plan import ASTEROID, plan, run, ship_info, sql_cache, world

from actors.contract_plan import build_suppliers, contract_job
from actors.jobs import JOBS, JobContext
from actors.travel import TravelState
from harness.crash import assert_crash_safe
from harness.fake_server import FakeServer
from models.contracts.contract import ContractOrder
from runtime.state import Status


def modes(server: FakeServer) -> set[str]:
    """The flight modes the server saw ships fly in."""
    return {mode for _, _, mode, _ in server.flights}


def mined_world() -> FakeServer:
    server = world(good="COPPER_ORE", units=20)
    server.add_ship("HAUL-1", "X1-TEST-A1")
    return server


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
async def test_mined_contract_trips_follow_the_switch(burn):
    server = mined_world()
    final = await run(server, plan(contract_id="C1", miners=["MINER-1"], haulers=["HAUL-1"], burn=burn))
    assert final.status is Status.DONE, final.last_error
    assert {ship for ship, _, _, _ in server.flights} >= {"MINER-1", "HAUL-1"}
    assert modes(server) == ({"BURN"} if burn else {"CRUISE"})


async def test_mined_burning_contract_is_crash_safe():
    await assert_crash_safe(mined_world, lambda: plan(contract_id="C1", miners=["MINER-1"], haulers=["HAUL-1"]),
                            cache=sql_cache)


def travels(node) -> list[TravelState]:
    """Every TravelState template in a supplier tree (its parts and theirs)."""
    found = [node] if isinstance(node, TravelState) else []
    for value in dict(node).values():
        for item in (value if isinstance(value, list) else [value]):
            if hasattr(item, "kind"):
                found += travels(item)
            elif isinstance(item, list):
                found += [t for sub in item for t in travels(sub)]
    return found


@pytest.mark.parametrize("burn", [True, False])
def test_build_suppliers_passes_the_switch_into_every_part(burn):
    state = plan(buyers=["BUY-1"], miners=["MINER-1"], haulers=["HAUL-1"], burn=burn)
    state.deliveries = [ContractOrder(tradeSymbol=g, destinationSymbol="X1-TEST-D4", unitsRequired=10,
                                      unitsFulfilled=0) for g in ("IRON_ORE", "COPPER_ORE")]
    state.sellers, state.mines = {"IRON_ORE": "X1-TEST-S1"}, {"COPPER_ORE": ASTEROID}
    suppliers = build_suppliers(state)
    assert all(s.burn is burn for s in suppliers)
    trips = [t for s in suppliers for t in travels(s)]
    assert len(trips) == 8 and all(t.allow_burn is burn for t in trips)  # init and reset of 4 ships
    mined = suppliers[-1].steps[0][0]
    assert mined.task.burn is burn and mined.terminate.burn is burn and suppliers[0].terminate.burn is burn


def test_jobs_read_the_switch_from_params():
    assert contract_job(ship_info(), {}).burn is True
    assert contract_job(ship_info(), {"burn": False}).burn is False
    laser = ship_info("M1").model_copy(update={"mounts": ["MOUNT_MINING_LASER_I"], "cargo_capacity": 8,
                                               "fuel_capacity": 100})
    hauler = ship_info("H1").model_copy(update={"fuel_capacity": 400})
    context = JobContext(now=FakeServer().clock.now(), idle_ships={"M1": laser, "H1": hauler})
    job = JOBS.get("mine_contract")
    assert job.build(laser, {}, context).burn is True
    assert job.build(laser, {"burn": False}, context).burn is False
