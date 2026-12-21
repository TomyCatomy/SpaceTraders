"""Ships into, out of and between operations through the dispatcher's control API: add, remove, move, hold, release."""
import pytest
from pydantic import ValidationError
from support.allocation import CYCLE, allocation_world, held, holder_kinds, quiet, start_pool
from support.dispatcher import STATION_B, policy, wait_for
from support.multi_ship import copies

from runtime.control import (
    AddMembers,
    ErrorKind,
    HoldShips,
    MoveMembers,
    ReleaseShips,
    RemoveMembers,
    SupervisorControl,
    parse_command,
)
from runtime.events import EventType


async def test_adding_and_removing_ships_by_id_and_by_count():
    async with allocation_world() as (supervisor, dispatcher):
        pool_id = await start_pool(dispatcher, ["SHIP-1"])
        added = await dispatcher.execute(AddMembers(operation_id=pool_id, ships=["SHIP-2", "SHIP-3"]))
        assert added.ok and added.ships == ["SHIP-2", "SHIP-3"]
        await quiet(supervisor, dispatcher)
        assert sorted(copies(supervisor, pool_id)) == ["SHIP-1", "SHIP-2", "SHIP-3"]

        removed = await dispatcher.execute(RemoveMembers(operation_id=pool_id, count=2))
        assert removed.ok and removed.ships == ["SHIP-3", "SHIP-2"]  # most recently added first
        assert held(dispatcher) == ["SHIP-2", "SHIP-3"] and holder_kinds(supervisor, "SHIP-3") == []
        removed = await dispatcher.execute(RemoveMembers(operation_id=pool_id, ships=["SHIP-1"], release=True))
        assert removed.ok and held(dispatcher) == ["SHIP-2", "SHIP-3"]


@pytest.mark.parametrize("command, kind", [
    (lambda pool: AddMembers(operation_id=pool, ships=["SHIP-9"]), ErrorKind.NOT_FOUND),
    (lambda pool: AddMembers(operation_id=pool, ships=["SHIP-1"]), ErrorKind.CONFLICT),  # already in it
    (lambda pool: AddMembers(operation_id="no-such-pool", ships=["SHIP-2"]), ErrorKind.NOT_FOUND),
    (lambda pool: RemoveMembers(operation_id=pool, ships=["SHIP-2"]), ErrorKind.CONFLICT),  # not in it
    (lambda pool: RemoveMembers(operation_id=pool, count=5), ErrorKind.CONFLICT),
    (lambda pool: RemoveMembers(operation_id=pool, count=1, finish_task=True), ErrorKind.INVALID),  # not cyclical
    (lambda pool: MoveMembers(operation_id=pool, to="no-such-pool", count=1), ErrorKind.NOT_FOUND),
    (lambda pool: HoldShips(ships=["SHIP-9"]), ErrorKind.NOT_FOUND),
])
async def test_erroneous_commands_fail_with_their_kind_and_change_nothing(command, kind):
    async with allocation_world() as (supervisor, dispatcher):
        pool_id = await start_pool(dispatcher, ["SHIP-1"])
        await quiet(supervisor, dispatcher)
        before = sorted(copies(supervisor, pool_id))
        result = await dispatcher.execute(command(pool_id))
        assert not result.ok and result.error_kind is kind, result.error
        assert sorted(copies(supervisor, pool_id)) == before and held(dispatcher) == []


async def test_removed_ships_stay_held_from_the_dispatcher_until_released():
    async with allocation_world(policy(STATION_B)) as (supervisor, dispatcher):
        await dispatcher.execute(HoldShips(ships=["SHIP-1", "SHIP-2", "SHIP-3", "SHIP-4"]))
        pool_id = await start_pool(dispatcher, ["SHIP-1", "SHIP-2"])
        assert held(dispatcher) == ["SHIP-3", "SHIP-4"]  # joining a pool lifts the hold
        await dispatcher.execute(RemoveMembers(operation_id=pool_id, ships=["SHIP-2"]))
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
        moved = await dispatcher.execute(MoveMembers(operation_id=source, to=target, ships=["SHIP-1"]))
        assert moved.ok and moved.ships == ["SHIP-1"] and moved.actor_id == target
        await quiet(supervisor, dispatcher)
        assert sorted(copies(supervisor, target)) == ["SHIP-1", "SHIP-3"]
        assert sorted(copies(supervisor, source)) == ["SHIP-2"] and held(dispatcher) == []


async def test_a_move_that_lets_the_task_finish_completes_in_the_background():
    async with allocation_world() as (supervisor, dispatcher):
        source = await start_pool(dispatcher, ["SHIP-1"], template=CYCLE, cyclical=True)
        target = await start_pool(dispatcher, ["SHIP-2"])
        await quiet(supervisor, dispatcher)
        copy = copies(supervisor, source)["SHIP-1"]
        supervisor.nudge(copy.actor_id)  # init ends: the task starts
        await wait_for(lambda: copies(supervisor, source)["SHIP-1"].in_task())
        events = supervisor.events.subscribe()

        moved = await dispatcher.execute(MoveMembers(operation_id=source, to=target, count=1, finish_task=True))
        assert moved.ok and moved.finishing == ["SHIP-1"] and held(dispatcher) == ["SHIP-1"]
        supervisor.nudge(copy.actor_id)  # the task ends: the move completes
        await wait_for(lambda: "SHIP-1" in copies(supervisor, target))
        await wait_for(lambda: held(dispatcher) == [])
        assert EventType.SHIPS_MOVED in [e.type for e in iter(events.get_nowait, None)]


async def test_hold_commands_need_a_dispatcher_and_commands_parse():
    async with allocation_world() as (supervisor, dispatcher):
        result = await SupervisorControl(supervisor).execute(HoldShips(ships=["SHIP-1"]))
        assert not result.ok and result.error_kind is ErrorKind.UNSUPPORTED
    assert isinstance(parse_command({"type": "move_members", "operation_id": "a", "to": "b", "count": 1}), MoveMembers)
    with pytest.raises(ValidationError):
        parse_command({"type": "remove_members", "operation_id": "a", "ships": ["S"], "count": 1})
    with pytest.raises(ValidationError):
        parse_command({"type": "remove_members", "operation_id": "a"})
    with pytest.raises(ValidationError):
        parse_command({"type": "assign_job", "ship": "S", "job": "station"})
