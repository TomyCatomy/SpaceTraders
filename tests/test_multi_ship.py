import asyncio
from enum import StrEnum
from typing import Literal

import pytest
from pydantic import ValidationError

from actors.cyclical import CyclicalState, Prepare
from actors.jobs import ShipInfo
from actors.multi_ship import (
    AllocationError,
    CyclicalMultiShipState,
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
                       running={"A": "a", "C": "c", "E": "e"}, outcomes={"B": "DONE", "D": "FAILED: x"})
    assert removal_order(s) == ["D", "B", "E", "C", "A"]


def cycle() -> CyclicalState:
    """One cycle: an init part, then the task; each holds the ship until nudged."""
    return CyclicalState(ship="", prepare=Prepare.INIT, init=HoldState(), task=HoldState())


def test_a_cyclical_pool_takes_only_cyclical_templates():
    CyclicalMultiShipState(template=cycle(), ships=["H1"])
    with pytest.raises(ValidationError):
        CyclicalMultiShipState(template=HoldState(), ships=["H1"])
    stored = CyclicalMultiShipState(template=cycle(), ships=["H1"]).model_dump(mode="json")
    assert isinstance(CyclicalMultiShipState.model_validate(stored).template, CyclicalState)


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
        pool_id = pools.start(HoldState(), HAULERS, ships="H1")
        await spin()
        assert await pools.add_ships(pool_id, "H2") == ["H2"]
        assert await pools.add_ships(pool_id, ["H3", "H4"]) == ["H3", "H4"]
        await spin()
        assert sorted(copies(supervisor, pool_id)) == ["H1", "H2", "H3", "H4"]
        assert pool(supervisor, pool_id).ships == ["H1", "H2", "H3", "H4"]
        assert supervisor.store.get(pool_id).ships == ["H1", "H2", "H3", "H4"]  # saved


async def test_erroneous_adds_and_starts_raise_and_change_nothing():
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
            pools.start(NoShipState(), ships=["H2"])
        with pytest.raises(AllocationError):
            pools.start(HoldState())  # no ships: it would end at once
        with pytest.raises(AllocationError):
            pools.start_cyclical(HoldState(), ships=["H2"])  # type: ignore[arg-type]
        assert holders(supervisor, "H2") == []


# --- ending ------------------------------------------------------------------------------------------------------

async def test_copies_run_once_and_the_pool_ends_when_all_have_ended():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), ships=["H1", "H2"])
        await spin()
        first = copies(supervisor, pool_id)["H1"].actor_id
        supervisor.nudge(first)
        await spin()
        s = pool(supervisor, pool_id)
        assert s.outcomes == {"H1": "DONE"} and s.idle() == ["H1"] and not s.finished  # not repeated
        assert holders(supervisor, "H1") == [pool_id]  # idle, still the pool's
        await pools.add_ships(pool_id, "H3")  # joins while H2 runs
        await spin()
        for copy in copies(supervisor, pool_id).values():
            supervisor.nudge(copy.actor_id)
        final = await supervisor.wait(pool_id)
        assert final.status is Status.DONE and final.completed == 3
        assert supervisor.leases.snapshot() == {} and supervisor.store.leases() == {}
        with pytest.raises(NotAPool):
            await pools.add_ships(pool_id, "H4")


async def test_a_failed_copy_fails_the_pool_once_every_copy_has_ended():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(fail=True), ships=["H1"])
        await spin()
        await pools.add_ships(pool_id, "H2")
        await spin()
        h1, h2 = copies(supervisor, pool_id)["H1"], copies(supervisor, pool_id)["H2"]
        supervisor.nudge(h1.actor_id)
        await spin()
        assert not pool(supervisor, pool_id).finished  # H2's copy still runs: not restarted, not ended
        await supervisor.cancel(h2.actor_id)
        final = await supervisor.wait(pool_id)
        assert final.status is Status.FAILED
        assert final.outcomes["H1"].startswith("FAILED") and "told to fail" in final.outcomes["H1"]
        assert final.outcomes["H2"].startswith("CANCELLED")
        assert supervisor.leases.snapshot() == {}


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
        await spin()
        assert pool(supervisor, pool_id).dropped == {}  # the pool saw the removed copy end
        assert pools.ships(pool_id) == ["H1", "H3"] and sorted(copies(supervisor, other)) == ["H2"]

        assert await pools.remove_ships(pool_id, ["H1", "H3"]) == ["H1", "H3"]
        final = await supervisor.wait(pool_id)  # nothing left: ends, DONE (removed copies do not count)
        assert final.status is Status.DONE and final.ships == [] and final.outcomes == {}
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
        with pytest.raises(AllocationError):  # only cyclical pools let a task finish
            await pools.remove_ships(pool_id, "H1", allow_finish_task=True)
        with pytest.raises(AllocationError):
            await pools.remove_ship_count(pool_id, 1, allow_finish_task=True)
        assert pools.ships(pool_id) == ["H1", "H2"] and pools.ships(elsewhere) == ["H3"]
        assert sorted(copies(supervisor, pool_id)) == ["H1", "H2"]
        assert await pools.remove_ship_count(pool_id, 0) == []


async def test_remove_by_count_returns_the_freed_ships_idle_first():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), HAULERS, ships=["H1", "H2", "H3", "H4"])
        await spin()
        supervisor.nudge(copies(supervisor, pool_id)["H1"].actor_id)  # H1's copy ends: H1 idle
        await spin()
        assert pool(supervisor, pool_id).idle() == ["H1"]

        freed = await pools.remove_ship_count(pool_id, 2)
        assert freed == ["H1", "H4"]  # the idle one, then the newest
        assert all(holders(supervisor, s) == [] for s in freed)
        assert pools.ships(pool_id) == ["H2", "H3"]
        assert await pools.remove_ship_count(pool_id, 2) == ["H3", "H2"]


# --- removing from a cyclical pool -------------------------------------------------------------------------------

async def start_cycles(supervisor: Supervisor, ships: list[str], in_task: list[str]) -> str:
    """A cyclical pool on `ships`; the copies of `in_task` are moved past their init into their task."""
    pool_id = control(supervisor).start_cyclical(cycle(), HAULERS, ships=ships)
    await spin()
    for ship in in_task:
        supervisor.nudge(copies(supervisor, pool_id)[ship].actor_id)  # the init part ends; the task starts
    await spin()
    assert all(copies(supervisor, pool_id)[ship].in_task() is (ship in in_task) for ship in ships)
    return pool_id


async def test_allow_finish_task_lets_a_copy_in_its_task_finish_before_handing_over_the_ship():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = await start_cycles(supervisor, ["H1", "H2"], in_task=["H1"])
        copy = copies(supervisor, pool_id)["H1"]

        removal = asyncio.create_task(pools.remove_ships(pool_id, "H1", allow_finish_task=True))
        await spin()
        assert not removal.done()  # waits for the task
        assert pools.ships(pool_id) == ["H2"]  # out of the pool at once ...
        assert holders(supervisor, "H1") == [copy.actor_id]  # ... but its copy holds it until the task ends
        assert supervisor.get(copy.actor_id).stop_requested

        supervisor.nudge(copy.actor_id)  # the task ends
        assert await removal == ["H1"]
        final = supervisor.store.get(copy.actor_id)
        assert final.status is Status.DONE and final.ran_task
        assert holders(supervisor, "H1") == []


async def test_allow_finish_task_still_cancels_a_copy_that_is_not_in_its_task():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = await start_cycles(supervisor, ["H1", "H2"], in_task=["H2"])
        h1 = copies(supervisor, pool_id)["H1"].actor_id  # still in its init part
        h2 = copies(supervisor, pool_id)["H2"].actor_id  # in its task
        removal = asyncio.create_task(pools.remove_ships(pool_id, ["H1", "H2"], allow_finish_task=True))
        await spin()
        assert supervisor.store.get(h1).status is Status.CANCELLED and holders(supervisor, "H1") == []
        assert not removal.done() and holders(supervisor, "H2") == [h2]
        supervisor.nudge(h2)
        assert await removal == ["H1", "H2"]
        assert supervisor.store.get(h2).status is Status.DONE and holders(supervisor, "H2") == []


async def test_without_the_flag_a_copy_in_its_task_is_cancelled():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = await start_cycles(supervisor, ["H1"], in_task=["H1"])
        copy = copies(supervisor, pool_id)["H1"].actor_id
        assert await pools.remove_ships(pool_id, ["H1"]) == ["H1"]
        assert supervisor.store.get(copy).status is Status.CANCELLED
        assert holders(supervisor, "H1") == []


# --- personal init actors (cyclical pools) ----------------------------------------------------------------------

def task_only() -> CyclicalState:
    return CyclicalState(ship="", task=HoldState())


async def test_each_ship_of_a_cyclical_pool_can_have_its_own_init_actor():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start_cyclical(task_only(), ships=["H1", "H2"], inits={"H1": HoldState()})
        await spin()
        running = copies(supervisor, pool_id)
        h1, h2 = running["H1"], running["H2"]
        assert h1.prepare is Prepare.INIT and h1.init is not None and not h1.in_task()  # its own init runs first
        assert h1.sub.ship == "H1"  # the init got the ship
        assert h2.init is None and h2.in_task()  # no init of its own: straight to the task
        supervisor.nudge(h1.actor_id)
        await spin()
        assert supervisor.get(h1.actor_id).in_task()

        await pools.add_ships(pool_id, ["H3", "H4"], inits={"H4": HoldState()})
        await spin()
        running = copies(supervisor, pool_id)
        assert running["H3"].in_task() and running["H4"].prepare is Prepare.INIT and not running["H4"].in_task()
        assert sorted(pool(supervisor, pool_id).inits) == ["H1", "H4"]
        assert isinstance(supervisor.store.get(pool_id).inits["H4"], HoldState)  # stored and loaded by kind

        await pools.remove_ships(pool_id, "H4")
        assert sorted(pool(supervisor, pool_id).inits) == ["H1"]  # forgotten with the ship


async def test_erroneous_inits_raise_and_change_nothing():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        with pytest.raises(AllocationError):
            pools.start_cyclical(task_only(), ships=["H1"], inits={"H2": HoldState()})  # H2 is not being added
        with pytest.raises(AllocationError):
            pools.start_cyclical(task_only(), ships=["H1"], inits={"H1": "travel"})  # type: ignore[dict-item]
        with pytest.raises(AllocationError):
            pools.start_cyclical(task_only(), ships=["H1"], inits={"H1": NoShipState()})  # no actor for it
        assert holders(supervisor, "H1") == []

        plain = pools.start(HoldState(), ships=["H1"])
        cyclical = pools.start_cyclical(task_only(), ships=["H2"])
        await spin()
        with pytest.raises(AllocationError):
            await pools.add_ships(plain, "H3", inits={"H3": HoldState()})  # only cyclical pools take inits
        with pytest.raises(AllocationError):
            await pools.add_ships(cyclical, "H3", inits={"H4": HoldState()})
        assert pools.ships(plain) == ["H1"] and pools.ships(cyclical) == ["H2"] and holders(supervisor, "H3") == []


# --- crashes -----------------------------------------------------------------------------------------------------

async def test_a_reloaded_pool_releases_copies_of_removed_ships_and_starts_missing_ones():
    store = StateStore.in_memory()
    async with supervisor_for(store) as supervisor:
        pool_id = control(supervisor).start(HoldState(), ships=["H1", "H2"])
        await spin()
        h1_copy = copies(supervisor, pool_id)["H1"].actor_id
    # As if the process died right after a remove of H1 and an add of H3 were saved, before anything else ran.
    saved = store.get(pool_id)
    del saved.running["H1"]
    saved.ships = ["H2", "H3"]
    saved.dropped = {h1_copy: False}
    store.save(saved)

    async with supervisor_for(store) as supervisor:
        supervisor.resume_all()
        await spin(200)
        assert store.get(h1_copy).status is Status.CANCELLED
        assert holders(supervisor, "H1") == []
        assert sorted(copies(supervisor, pool_id)) == ["H2", "H3"]
        s = pool(supervisor, pool_id)
        assert s.dropped == {} and s.ships == ["H2", "H3"]


async def test_a_reloaded_cyclical_pool_still_lets_a_removed_ships_task_finish():
    store = StateStore.in_memory()
    async with supervisor_for(store) as supervisor:
        pool_id = await start_cycles(supervisor, ["H1", "H2"], in_task=["H1"])
        h1_copy = copies(supervisor, pool_id)["H1"].actor_id
    saved = store.get(pool_id)  # as if it died right after `remove_ships(H1, allow_finish_task=True)` was saved
    del saved.running["H1"]
    saved.ships = ["H2"]
    saved.dropped = {h1_copy: True}
    store.save(saved)

    async with supervisor_for(store) as supervisor:
        supervisor.resume_all()
        await spin(200)
        assert holders(supervisor, "H1") == [h1_copy] and supervisor.get(h1_copy).stop_requested
        supervisor.nudge(h1_copy)
        final = await supervisor.wait(h1_copy)
        assert final.status is Status.DONE and final.ran_task
        await spin()
        assert holders(supervisor, "H1") == [] and pool(supervisor, pool_id).dropped == {}


def two_ship_world() -> FakeServer:
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40)
    server.add_waypoint("X1-TEST-C3", 0, 50)
    server.add_ship("H1", "X1-TEST-A1")
    server.add_ship("H2", "X1-TEST-A1", status="IN_ORBIT")
    return server


async def test_a_pool_is_crash_safe():
    report = await assert_crash_safe(
        two_ship_world,
        lambda: MultiShipState(template=NavigateState(ship="", dest="X1-TEST-B2"), ships=["H1", "H2"]))
    assert report.scenarios == 2 * report.reference_calls > 0


async def test_a_cyclical_pool_with_a_personal_init_is_crash_safe():
    report = await assert_crash_safe(
        two_ship_world,
        lambda: CyclicalMultiShipState(template=CyclicalState(ship="", task=NavigateState(ship="", dest="X1-TEST-B2")),
                                       ships=["H1", "H2"], inits={"H1": NavigateState(ship="", dest="X1-TEST-C3")}))
    assert report.scenarios == 2 * report.reference_calls > 0
