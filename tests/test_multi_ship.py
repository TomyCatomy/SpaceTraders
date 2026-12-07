import asyncio
from enum import StrEnum
from typing import Literal

import pytest

from actors.jobs import ShipInfo
from actors.multi_ship import (
    AllocationError,
    MultiShipControl,
    MultiShipState,
    NotAPool,
    NotEnoughShips,
    PrerequisitesNotMet,
    ShipAlreadyHeld,
    ShipLeased,
    ShipNotHeld,
    ShipPrerequisites,
    UnknownShip,
    removal_order,
    restart_backoff,
)
from actors.navigate import NavigateState
from harness.crash import assert_crash_safe, make_api
from harness.fake_server import FakeServer
from runtime.actor import Actor, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

# --- a template actor the test controls --------------------------------------------------------------------------


class HoldPhase(StrEnum):
    PARK = "PARK"
    END = "END"


class WorkError(Exception):
    pass


class HoldState(BaseState):
    """Holds its ship until nudged, then ends DONE (or FAILED with `fail`). No API calls."""
    kind: Literal["test_pool_hold"] = "test_pool_hold"
    phase: HoldPhase = HoldPhase.PARK
    ship: str = ""
    fail: bool = False

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)} if self.ship else set()


async def hold_park(s: HoldState, ctx: StepContext) -> Outcome:
    s.awaiting_nudge = True
    return HoldPhase.END


async def hold_end(s: HoldState, ctx: StepContext) -> Outcome:
    if s.fail:
        raise WorkError("told to fail")
    return None


class Hold(Actor[HoldState]):
    State = HoldState
    steps = {HoldPhase.PARK: hold_park, HoldPhase.END: hold_end}

    @staticmethod
    async def reconcile(s: HoldState, ctx: StepContext) -> None:
        s.awaiting_nudge = s.phase is HoldPhase.END  # a reloaded copy keeps waiting for its nudge

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, WorkError)


class NoShipState(BaseState):
    kind: Literal["test_pool_no_ship"] = "test_pool_no_ship"
    phase: HoldPhase = HoldPhase.PARK


# --- fixtures ----------------------------------------------------------------------------------------------------

def ship(symbol: str, role: str = "HAULER", cargo: int = 40, mounts: list[str] | None = None) -> ShipInfo:
    return ShipInfo(symbol=symbol, role=role, frame="FRAME_LIGHT_FREIGHTER", system="X1-TEST",
                    waypoint="X1-TEST-A1", nav_status="DOCKED", cargo_capacity=cargo, fuel_capacity=100,
                    mounts=mounts or [])


FLEET = {s.symbol: s for s in [ship("H1"), ship("H2"), ship("H3"), ship("H4"),
                               ship("M1", role="EXCAVATOR", mounts=["MOUNT_MINING_LASER_II"]),
                               ship("TINY", cargo=0)]}


def supervisor_for(store: StateStore | None = None) -> Supervisor:
    server = FakeServer()
    return Supervisor(StepContext(make_api(server.transport()), server.clock), store or StateStore.in_memory())


async def spin(times: int = 50) -> None:
    for _ in range(times):
        await asyncio.sleep(0)


def control(supervisor: Supervisor) -> MultiShipControl:
    return MultiShipControl(supervisor, lambda: FLEET)


def pool(supervisor: Supervisor, actor_id: str) -> MultiShipState:
    return supervisor.get(actor_id)  # type: ignore[return-value]


def copies(supervisor: Supervisor, actor_id: str) -> dict[str, HoldState]:
    """ship -> the live state of its running copy."""
    out = {}
    for child_id in supervisor.store.children_of(actor_id):
        state = supervisor.get(child_id)
        if state is not None and not state.finished:
            out[state.ship] = state
    return out


def holders(supervisor: Supervisor, symbol: str) -> list[str]:
    return supervisor.leases.holders(ship_lease(symbol))


HAULERS = ShipPrerequisites(roles=["HAULER"], min_cargo_capacity=10)


# --- prerequisites -----------------------------------------------------------------------------------------------

def test_prerequisites_name_what_is_missing():
    assert HAULERS.problems(FLEET["H1"]) == []
    assert HAULERS.problems(FLEET["M1"]) == ["role EXCAVATOR not in ['HAULER']"]
    assert HAULERS.problems(FLEET["TINY"]) == ["cargo capacity 0 < 10"]
    miners = ShipPrerequisites(mounts=["MOUNT_MINING_LASER"], can_survey=False, system="X1-TEST")
    assert miners.problems(FLEET["M1"]) == []
    assert miners.problems(FLEET["H1"]) == ["no MOUNT_MINING_LASER mount"]


def test_removal_order_takes_idle_ships_first_then_the_newest():
    s = MultiShipState(template=HoldState(), ships=["A", "B", "C", "D", "E"],
                       running={"A": "a", "C": "c", "E": "e"}, stalled={"B": "failed"})
    assert removal_order(s) == ["B", "D", "E", "C", "A"]


# --- adding ------------------------------------------------------------------------------------------------------

async def test_start_runs_the_template_on_each_ship_and_leases_them():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), HAULERS, ships=["H1", "H2"])
        await spin()
        assert pools.ships(pool_id) == ["H1", "H2"]
        running = copies(supervisor, pool_id)
        assert sorted(running) == ["H1", "H2"]
        assert holders(supervisor, "H1") == [pool_id, running["H1"].actor_id]  # lent to the copy
        assert supervisor.store.leases()[ship_lease("H2")] == sorted([pool_id, running["H2"].actor_id])


async def test_add_ships_starts_copies_at_once_by_id_or_list():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), HAULERS)
        await spin()
        assert await pools.add_ships(pool_id, "H1") == ["H1"]
        assert await pools.add_ships(pool_id, ["H2", "H3"]) == ["H2", "H3"]
        await spin()
        assert sorted(copies(supervisor, pool_id)) == ["H1", "H2", "H3"]
        assert pool(supervisor, pool_id).ships == ["H1", "H2", "H3"]
        assert supervisor.store.get(pool_id).ships == ["H1", "H2", "H3"]  # saved


async def test_erroneous_adds_raise_and_change_nothing():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        other = HoldState(ship="H4")
        supervisor.add(other)  # another actor holds H4
        pool_id = pools.start(HoldState(), HAULERS, ships=["H1"])
        await spin()
        cases = [
            (["NOPE"], UnknownShip),
            (["H2", "NOPE"], UnknownShip),  # all or nothing: H2 is not added either
            (["M1"], PrerequisitesNotMet),
            (["TINY"], PrerequisitesNotMet),
            (["H1"], ShipAlreadyHeld),
            (["H2", "H1"], ShipAlreadyHeld),
            (["H4"], ShipLeased),
            (["H2", "H2"], AllocationError),
        ]
        for ships, error in cases:
            with pytest.raises(error):
                await pools.add_ships(pool_id, ships)
        await spin()
        assert pools.ships(pool_id) == ["H1"]
        assert holders(supervisor, "H2") == [] and holders(supervisor, "H4") == [other.actor_id]
        assert sorted(copies(supervisor, pool_id)) == ["H1"]

        with pytest.raises(NotAPool):
            await pools.add_ships("nobody", "H2")
        with pytest.raises(NotAPool):
            await pools.add_ships(other.actor_id, "H2")  # not a pool
        with pytest.raises(ShipLeased):
            pools.start(HoldState(), ships=["H1"])  # the first pool holds H1
        with pytest.raises(AllocationError):
            pools.start(NoShipState())


# --- removing ----------------------------------------------------------------------------------------------------

async def test_remove_ships_by_id_cancels_their_copies_and_frees_them_at_once():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), HAULERS, ships=["H1", "H2", "H3"])
        await spin()
        h2_copy = copies(supervisor, pool_id)["H2"].actor_id

        assert await pools.remove_ships(pool_id, "H2") == ["H2"]
        assert holders(supervisor, "H2") == []  # free on return
        assert supervisor.store.get(h2_copy).status is Status.CANCELLED
        other = pools.start(HoldState(), ships=["H2"])  # so it can go elsewhere right away
        assert await pools.remove_ships(pool_id, ["H1", "H3"]) == ["H1", "H3"]
        await spin()
        assert pools.ships(pool_id) == [] and copies(supervisor, pool_id) == {}
        assert pool(supervisor, pool_id).dropped == []  # the pool saw its removed copies end
        assert sorted(copies(supervisor, other)) == ["H2"]
        assert not pool(supervisor, pool_id).finished  # an empty pool waits for ships
        assert sorted(supervisor.store.leases()) == [ship_lease("H2")]


async def test_erroneous_removes_raise_and_change_nothing():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), HAULERS, ships=["H1", "H2"])
        elsewhere = pools.start(HoldState(), ships=["H3"])
        await spin()
        for ships, error in [(["H3"], ShipNotHeld), (["NOPE"], ShipNotHeld), (["H1", "H3"], ShipNotHeld),
                             (["H1", "H1"], AllocationError)]:
            with pytest.raises(error):
                await pools.remove_ships(pool_id, ships)
        with pytest.raises(NotEnoughShips):
            await pools.remove_ship_count(pool_id, 3)
        for bad in (-1, 1.5, True):
            with pytest.raises(AllocationError):
                await pools.remove_ship_count(pool_id, bad)  # type: ignore[arg-type]
        assert pools.ships(pool_id) == ["H1", "H2"] and pools.ships(elsewhere) == ["H3"]
        assert sorted(copies(supervisor, pool_id)) == ["H1", "H2"]
        assert await pools.remove_ship_count(pool_id, 0) == []


async def test_remove_by_count_returns_the_freed_ships_idle_first():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), HAULERS, ships=["H1", "H2", "H3", "H4"], repeat=False)
        await spin()
        supervisor.nudge(copies(supervisor, pool_id)["H1"].actor_id)  # H1's copy ends: H1 idle (repeat off)
        await spin()
        assert pool(supervisor, pool_id).stalled == {"H1": "done (repeat is off)"}

        freed = await pools.remove_ship_count(pool_id, 2)
        assert freed == ["H1", "H4"]  # the idle one, then the newest
        assert all(holders(supervisor, s) == [] for s in freed)
        assert pools.ships(pool_id) == ["H2", "H3"]
        assert await pools.remove_ship_count(pool_id, 2) == ["H3", "H2"]


async def test_cancelling_the_pool_cancels_the_copies():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), ships=["H1", "H2"])
        await spin()
        await supervisor.cancel(pool_id)
        assert supervisor.leases.snapshot() == {}
        assert all(supervisor.store.get(c).status is Status.CANCELLED for c in supervisor.store.children_of(pool_id))
        with pytest.raises(NotAPool):
            await pools.add_ships(pool_id, "H3")


# --- copies ending -----------------------------------------------------------------------------------------------

async def test_a_finished_copy_is_started_again():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), ships=["H1"])
        await spin()
        first = copies(supervisor, pool_id)["H1"].actor_id
        supervisor.nudge(first)
        await spin()
        second = copies(supervisor, pool_id)["H1"].actor_id
        assert second != first and supervisor.store.get(first).status is Status.DONE
        assert pool(supervisor, pool_id).completed == 1
        assert holders(supervisor, "H1") == [pool_id, second]


async def test_a_failing_copy_is_restarted_with_backoff_then_its_ship_stalls():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(fail=True), ships=["H1", "H2"], max_restarts=2)
        await spin()
        started = []
        for _ in range(3):  # the first run and two restarts
            copy = copies(supervisor, pool_id)["H1"].actor_id
            started.append(copy)
            supervisor.nudge(copy)
            await spin(200)  # the restart backoff passes on the fake clock
        s = pool(supervisor, pool_id)
        assert len(set(started)) == 3
        assert "H1" not in copies(supervisor, pool_id)
        assert s.stalled["H1"].startswith("failed after 2 restarts") and "told to fail" in s.problems["H1"]
        assert holders(supervisor, "H1") == [pool_id]  # idle, still the pool's
        assert sorted(copies(supervisor, pool_id)) == ["H2"]
        assert restart_backoff(0).total_seconds() == 60 and restart_backoff(10).total_seconds() == 3600
        assert await pools.remove_ship_count(pool_id, 1) == ["H1"]  # the stalled ship goes first


# --- crashes -----------------------------------------------------------------------------------------------------

async def test_a_reloaded_pool_cancels_copies_of_removed_ships_and_starts_missing_ones():
    store = StateStore.in_memory()
    async with supervisor_for(store) as supervisor:
        pool_id = control(supervisor).start(HoldState(), ships=["H1", "H2"])
        await spin()
        h1_copy = copies(supervisor, pool_id)["H1"].actor_id
    # As if the process died right after a remove of H1 and an add of H3 were saved, before anything else ran.
    saved = store.get(pool_id)
    del saved.running["H1"]
    saved.ships = ["H2", "H3"]
    saved.dropped = [h1_copy]
    store.save(saved)

    async with supervisor_for(store) as supervisor:
        supervisor.resume_all()
        await spin(200)
        assert store.get(h1_copy).status is Status.CANCELLED
        assert holders(supervisor, "H1") == []
        assert sorted(copies(supervisor, pool_id)) == ["H2", "H3"]
        s = pool(supervisor, pool_id)
        assert s.dropped == [] and s.ships == ["H2", "H3"]


def two_ship_world() -> FakeServer:
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40)
    server.add_ship("H1", "X1-TEST-A1")
    server.add_ship("H2", "X1-TEST-A1", status="IN_ORBIT")
    return server


async def test_a_pool_running_a_template_once_per_ship_is_crash_safe():
    report = await assert_crash_safe(
        two_ship_world,
        lambda: MultiShipState(template=NavigateState(ship="", dest="X1-TEST-B2"), ships=["H1", "H2"],
                               repeat=False, finish_when_idle=True))
    assert report.scenarios == 2 * report.reference_calls > 0


async def test_finish_when_idle_ends_the_pool_once_every_ship_ran_the_template():
    async with supervisor_for() as supervisor:
        pool_id = control(supervisor).start(HoldState(), ships=["H1", "H2"], repeat=False, finish_when_idle=True)
        await spin()
        for copy in copies(supervisor, pool_id).values():
            supervisor.nudge(copy.actor_id)
        final = await supervisor.wait(pool_id)
        assert final.status is Status.DONE and final.completed == 2 and supervisor.leases.snapshot() == {}
