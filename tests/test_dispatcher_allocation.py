"""Manual allocation through the dispatcher's control API: pools, holds and assigning a job by hand."""
import pytest
from pydantic import ValidationError
from support.allocation import CYCLE, HOLD, allocation_world, held, holder_kinds, quiet, start_pool
from support.dispatcher import STATION_B, B, policy, wait_for
from support.multi_ship import copies

from runtime.control import (
    AddShips,
    AssignJob,
    ErrorKind,
    HoldShips,
    MoveShips,
    ReleaseShips,
    RemoveShips,
    StartPool,
    SupervisorControl,
    parse_command,
)
from runtime.events import EventType


async def test_a_pool_started_by_command_runs_a_copy_on_each_ship_and_shows_the_rest_as_candidates():
    async with allocation_world() as (supervisor, dispatcher):
        pool_id = await start_pool(dispatcher, ["SHIP-1", "SHIP-2"], prerequisites={"roles": ["COMMAND"]})
        await quiet(supervisor, dispatcher)
        [view] = dispatcher.pools()
        assert view["actor_id"] == pool_id and view["template_kind"] == "test_pool_hold" and not view["cyclical"]
        assert [m["ship"] for m in view["ships"]] == ["SHIP-1", "SHIP-2"]
        assert all(m["copy"]["phase"] == "END" and m["outcome"] is None for m in view["ships"])
        assert view["ships"][0]["location"]["waypoint"] == "X1-TEST-A1"
        candidates = {c["ship"]: c for c in view["candidates"]}
        assert sorted(candidates) == ["SHIP-3", "SHIP-4"] and all(c["free"] and not c["problems"]
                                                                 for c in candidates.values())
        assert dispatcher.pool(pool_id) == view and dispatcher.pool("nope") is None


async def test_adding_and_removing_ships_by_id_and_by_count():
    async with allocation_world() as (supervisor, dispatcher):
        pool_id = await start_pool(dispatcher, ["SHIP-1"])
        added = await dispatcher.execute(AddShips(actor_id=pool_id, ships=["SHIP-2", "SHIP-3"]))
        assert added.ok and added.ships == ["SHIP-2", "SHIP-3"]
        await quiet(supervisor, dispatcher)
        assert sorted(copies(supervisor, pool_id)) == ["SHIP-1", "SHIP-2", "SHIP-3"]

        removed = await dispatcher.execute(RemoveShips(actor_id=pool_id, count=2))
        assert removed.ok and removed.ships == ["SHIP-3", "SHIP-2"]  # most recently added first
        assert held(dispatcher) == ["SHIP-2", "SHIP-3"] and holder_kinds(supervisor, "SHIP-3") == []
        removed = await dispatcher.execute(RemoveShips(actor_id=pool_id, ships=["SHIP-1"], hold=False))
        assert removed.ok and held(dispatcher) == ["SHIP-2", "SHIP-3"]
        assert dispatcher.pool(pool_id)["ships"] == []


@pytest.mark.parametrize("command, kind", [
    (lambda pool: AddShips(actor_id=pool, ships=["SHIP-9"]), ErrorKind.NOT_FOUND),
    (lambda pool: AddShips(actor_id=pool, ships=["SHIP-1"]), ErrorKind.CONFLICT),  # already in it
    (lambda pool: AddShips(actor_id="no-such-pool", ships=["SHIP-2"]), ErrorKind.NOT_FOUND),
    (lambda pool: RemoveShips(actor_id=pool, ships=["SHIP-2"]), ErrorKind.CONFLICT),  # not in it
    (lambda pool: RemoveShips(actor_id=pool, count=5), ErrorKind.CONFLICT),
    (lambda pool: RemoveShips(actor_id=pool, count=1, allow_finish_task=True), ErrorKind.INVALID),  # not cyclical
    (lambda pool: StartPool(template=HOLD, ships=["SHIP-1"]), ErrorKind.CONFLICT),  # leased by the pool
    (lambda pool: StartPool(template=HOLD, ships=["SHIP-2"], prerequisites={"roles": ["HAULER"]}),
     ErrorKind.INVALID),
    (lambda pool: StartPool(template={"kind": "no_such_kind"}, ships=["SHIP-2"]), ErrorKind.INVALID),
    (lambda pool: StartPool(template=HOLD, ships=["SHIP-2"], inits={"SHIP-2": HOLD}), ErrorKind.INVALID),
    (lambda pool: MoveShips(from_actor_id=pool, to_actor_id="no-such-pool", count=1), ErrorKind.NOT_FOUND),
    (lambda pool: HoldShips(ships=["SHIP-9"]), ErrorKind.NOT_FOUND),
    (lambda pool: AssignJob(ship="SHIP-2", job="no_such_job"), ErrorKind.INVALID),
    (lambda pool: AssignJob(ship="SHIP-1", job="station", params={"waypoint": B}), ErrorKind.CONFLICT),
])
async def test_erroneous_commands_fail_with_their_kind_and_change_nothing(command, kind):
    async with allocation_world() as (supervisor, dispatcher):
        pool_id = await start_pool(dispatcher, ["SHIP-1"])
        await quiet(supervisor, dispatcher)
        before = dispatcher.pool(pool_id)
        result = await dispatcher.execute(command(pool_id))
        assert not result.ok and result.error_kind is kind, result.error
        assert dispatcher.pool(pool_id) == before and held(dispatcher) == []


async def test_removed_ships_stay_held_from_the_dispatcher_until_released():
    async with allocation_world(policy(STATION_B)) as (supervisor, dispatcher):
        await dispatcher.execute(HoldShips(ships=["SHIP-1", "SHIP-2", "SHIP-3", "SHIP-4"]))
        pool_id = await start_pool(dispatcher, ["SHIP-1", "SHIP-2"])
        assert held(dispatcher) == ["SHIP-3", "SHIP-4"]  # joining a pool lifts the hold
        await dispatcher.execute(RemoveShips(actor_id=pool_id, ships=["SHIP-2"]))
        await quiet(supervisor, dispatcher)
        assert holder_kinds(supervisor, "SHIP-2") == [] and "SHIP-2" in held(dispatcher)

        assert (await dispatcher.execute(ReleaseShips(ships=["SHIP-2"]))).ok
        state = dispatcher._dispatcher_state
        await wait_for(lambda: "SHIP-2" in state().assignments or "SHIP-2" in state().last_outcome)  # a station job
        assert held(dispatcher) == ["SHIP-3", "SHIP-4"]


async def test_moving_ships_between_pools():
    async with allocation_world() as (supervisor, dispatcher):
        source = await start_pool(dispatcher, ["SHIP-1", "SHIP-2"])
        target = await start_pool(dispatcher, ["SHIP-3"])
        moved = await dispatcher.execute(MoveShips(from_actor_id=source, to_actor_id=target, ships=["SHIP-1"]))
        assert moved.ok and moved.ships == ["SHIP-1"] and moved.actor_id == target
        await quiet(supervisor, dispatcher)
        assert sorted(copies(supervisor, target)) == ["SHIP-1", "SHIP-3"]
        assert sorted(copies(supervisor, source)) == ["SHIP-2"] and held(dispatcher) == []


async def test_a_move_that_lets_the_task_finish_completes_in_the_background():
    async with allocation_world() as (supervisor, dispatcher):
        source = await start_pool(dispatcher, ["SHIP-1"], template=CYCLE, cyclical=True)
        target = await start_pool(dispatcher, ["SHIP-2"])
        await quiet(supervisor, dispatcher)
        supervisor.nudge(copies(supervisor, source)["SHIP-1"].actor_id)  # init ends: the task starts
        await wait_for(lambda: copies(supervisor, source)["SHIP-1"].in_task())
        events = supervisor.events.subscribe()

        moved = await dispatcher.execute(MoveShips(from_actor_id=source, to_actor_id=target, count=1,
                                                   allow_finish_task=True))
        assert moved.ok and moved.finishing == ["SHIP-1"] and held(dispatcher) == ["SHIP-1"]
        supervisor.nudge(dispatcher.pool(source)["releasing"][0]["copy_actor_id"])  # the task ends: the move completes
        await wait_for(lambda: "SHIP-1" in copies(supervisor, target))
        await wait_for(lambda: held(dispatcher) == [])
        assert EventType.SHIPS_MOVED in [e.type for e in iter(events.get_nowait, None)]


async def test_assigning_a_job_by_hand_lifts_the_hold_and_is_an_assignment():
    async with allocation_world() as (supervisor, dispatcher):
        await dispatcher.execute(HoldShips(ships=["SHIP-2"]))
        result = await dispatcher.execute(AssignJob(ship="SHIP-2", job="station", params={"waypoint": B}))
        assert result.ok and result.state["kind"] == "travel" and held(dispatcher) == []
        assert dispatcher._dispatcher_state().assignments["SHIP-2"].actor_id == result.actor_id
        await wait_for(lambda: supervisor.get(result.actor_id).finished or supervisor.is_parked(result.actor_id))


async def test_allocation_commands_need_a_dispatcher_and_parse_as_commands():
    async with allocation_world() as (supervisor, dispatcher):
        result = await SupervisorControl(supervisor).execute(HoldShips(ships=["SHIP-1"]))
        assert not result.ok and result.error_kind is ErrorKind.UNSUPPORTED
    assert isinstance(parse_command({"type": "move_ships", "from_actor_id": "a", "to_actor_id": "b", "count": 1}),
                      MoveShips)
    with pytest.raises(ValidationError):
        parse_command({"type": "remove_ships", "actor_id": "a", "ships": ["S"], "count": 1})
    with pytest.raises(ValidationError):
        parse_command({"type": "remove_ships", "actor_id": "a"})
