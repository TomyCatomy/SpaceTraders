"""Stay: keep a ship at a waypoint until cancelled; BuyShips buys where one of our ships is docked, without moving."""
import asyncio

from support.buy_ships import A1, MINER, SYSTEM, T0, Y1, new_ships, sql_cache, world

from actors.buy_ships import BuyShipsState
from actors.jobs import JobContext, ShipInfo
from actors.stay import StayPhase, StayState, stay_job
from harness.crash import Crash, CrashingTransport, assert_crash_safe, make_api
from runtime.actor import StepContext
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

PROBE = "SHIP-2"


async def _parked(supervisor: Supervisor, actor_id: str, waiting: asyncio.Task | None = None) -> None:
    for _ in range(5000):
        if supervisor.is_parked(actor_id):
            return
        if waiting is not None and waiting.done():
            waiting.result()  # re-raises a Crash
        await asyncio.sleep(0)
    raise AssertionError(f"{actor_id} never parked")


async def _run(server, store, state=None, crash_at=None, mode="before") -> None:
    """Run a new stay actor (or resume the stored ones) until it is parked; a Crash propagates."""
    ctx = StepContext(make_api(CrashingTransport(server, crash_at, mode)), server.clock)
    async with Supervisor(ctx, store) as supervisor:
        if state is not None:
            supervisor.add(state)
        else:
            supervisor.resume_all()
        actor_id = state.actor_id if state is not None else store.load(Status.RUNNING)[0].actor_id
        await _parked(supervisor, actor_id, asyncio.ensure_future(supervisor.wait(actor_id)))


async def test_stay_flies_docks_and_holds_the_ship_until_cancelled():
    server, store = world(), StateStore.in_memory()
    stay = StayState(ship=PROBE, at=Y1)
    ctx = StepContext(make_api(server.transport()), server.clock)
    async with Supervisor(ctx, store) as supervisor:
        supervisor.add(stay)
        await _parked(supervisor, stay.actor_id)
        calls = len(server.calls)
        for _ in range(200):  # parked: no requests while it waits
            await asyncio.sleep(0)
        assert len(server.calls) == calls
        assert (server.ships[PROBE].location, server.ships[PROBE].status) == (Y1, "DOCKED")
        assert supervisor.get(stay.actor_id).phase is StayPhase.STAY
        assert supervisor.leases.snapshot()[ship_lease(PROBE)] == [stay.actor_id]
        await supervisor.cancel(stay.actor_id)
        assert ship_lease(PROBE) not in supervisor.leases.snapshot()


async def test_stay_ends_up_parked_there_after_a_crash_at_any_request():
    reference = world()
    await _run(reference, StateStore.in_memory(), StayState(ship=PROBE, at=Y1))
    total = len(reference.calls)
    for crash_at in range(total):
        for mode in ("before", "after"):
            server, store = world(), StateStore.in_memory()
            try:
                await _run(server, store, StayState(ship=PROBE, at=Y1), crash_at, mode)
            except Crash:
                pass
            await _run(server, store)
            assert (server.ships[PROBE].location, server.ships[PROBE].status) == (Y1, "DOCKED")
            assert len(store.load(Status.RUNNING)) == 1


def test_stay_job_keeps_ships_of_its_system():
    probe = ShipInfo(symbol=PROBE, system=SYSTEM, waypoint=A1, role="SATELLITE", frame="FRAME_PROBE",
                     nav_status="DOCKED")
    state = stay_job(probe, {"waypoint": Y1})
    assert (state.ship, state.at, state.dock) == (PROBE, Y1, True)
    assert stay_job(probe, {"waypoint": "X1-ELSE-Y1"}) is None


def test_a_unique_stay_declines_a_waypoint_another_ship_keeps():
    probe = ShipInfo(symbol=PROBE, system=SYSTEM, waypoint=A1, role="SATELLITE", frame="FRAME_PROBE",
                     nav_status="DOCKED")
    other = StayState(ship="SHIP-9", at=Y1)
    context = JobContext(now=T0, running_states=lambda: [other])
    assert stay_job(probe, {"waypoint": Y1, "unique": True}, context) is None
    assert stay_job(probe, {"waypoint": Y1}, context) is not None  # without `unique` any number may stay
    mine = JobContext(now=T0, running_states=lambda: [StayState(ship=PROBE, at=Y1)])
    assert stay_job(probe, {"waypoint": Y1, "unique": True}, mine).at == Y1


async def test_buy_ships_buys_where_a_stationed_probe_is_docked_without_moving_anything():
    server = world()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=sql_cache(store := StateStore.in_memory()))
    async with Supervisor(ctx, store) as supervisor:
        stay = StayState(ship=PROBE, at=Y1)
        supervisor.add(stay)
        await _parked(supervisor, stay.actor_id)
        flights = list(server.flights)
        buy = BuyShipsState(order={MINER: 1})
        supervisor.add(buy)
        final = await supervisor.wait(buy.actor_id)
        assert final.status is Status.DONE, final.last_error
        assert final.ship is None and [b.shipyard for b in final.bought] == [Y1]
        assert server.flights == flights  # no presence ship flew; SHIP-1 stayed at A1
        assert supervisor.leases.snapshot()[ship_lease(PROBE)] == [stay.actor_id]
    assert list(new_ships(server).values()) == [("EXCAVATOR", Y1, "DOCKED")]


def _probe_docked_at_y1():
    server = world()
    server.ships[PROBE].location = Y1
    return server


async def test_buy_ships_with_a_stationed_probe_is_crash_safe():
    await assert_crash_safe(_probe_docked_at_y1, lambda: BuyShipsState(order={MINER: 1}), cache=sql_cache)
