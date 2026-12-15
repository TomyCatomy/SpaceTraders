"""BuyShips at a shipyard in another system: the presence ship jumps there first (allow_jump), or is there already."""
from support.buy_ships import _fetch
from support.jump import A1, G1, G2, HOME, M2, NB, gate_cache, two_systems

from actors.buy_ships import BuyShipsState, buy_ships_job
from actors.fetch import FetchShipsState
from actors.jobs import JobContext, ShipInfo
from harness.crash import assert_crash_safe, run_actor
from runtime.state import Status
from runtime.store import StateStore

MINER = "SHIP_MINING_DRONE"


def yard_world():
    """support.jump's two systems; M2 in X1-NB sells mining drones (40,000, +1,000 per purchase)."""
    server = two_systems(credits=300_000)
    server.add_shipyard(M2, MINER, price=40_000, price_step=1_000)
    return server


def order(**kwargs) -> BuyShipsState:
    return BuyShipsState(order={MINER: 2}, ship="SHIP-1", shipyard=M2, **kwargs)


async def test_the_presence_ship_jumps_to_the_far_shipyard_and_buys_there():
    server = yard_world()
    final, _ = await run_actor(server, StateStore.in_memory(), order(allow_jump=True))
    assert final.status is Status.DONE, final.last_error
    assert server.jumps == [("SHIP-1", G1, G2)] and server.ships["SHIP-1"].location == M2
    bought = {s.symbol: s.location for s in server.ships.values() if s.symbol.startswith("TESTER")}
    assert list(bought.values()) == [M2, M2] and final.spent == 81_000
    assert server.credits == 300_000 - 81_000 - 5_000


async def test_without_allow_jump_the_far_shipyard_fails_the_order():
    final, _ = await run_actor(yard_world(), StateStore.in_memory(), order())
    assert final.status is Status.FAILED and "allow_jump" in final.last_error and final.bought == []


async def test_a_ship_sent_ahead_buys_without_jumping():
    server = yard_world()
    server.ships["SHIP-1"].location = "X1-NB-M1"
    final, _ = await run_actor(server, StateStore.in_memory(), BuyShipsState(order={MINER: 1}, system=NB))
    assert final.status is Status.DONE and final.ship == "SHIP-1" and server.jumps == []


async def test_buying_across_the_gate_is_crash_safe():
    await assert_crash_safe(yard_world, lambda: order(allow_jump=True))


async def test_the_job_takes_a_ship_of_another_system_only_with_jump():
    server, store = yard_world(), StateStore.in_memory()
    cache = gate_cache(store)
    await _fetch(server, cache, FetchShipsState())  # the dispatcher's scan: the complete ship list
    ship = ShipInfo(symbol="SHIP-1", role="COMMAND", frame="FRAME_FRIGATE", system=HOME, waypoint=A1,
                    nav_status="DOCKED")
    context = JobContext(now=server.clock.now(), cache=cache)
    params = {"order": {MINER: 1}, "shipyard": M2}
    assert buy_ships_job(ship, params, context) is None
    job = buy_ships_job(ship, {**params, "jump": True}, context)
    assert job is not None and job.allow_jump and job.system == NB
