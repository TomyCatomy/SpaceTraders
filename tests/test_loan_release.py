"""A borrower releases the ships it borrowed (remove, move), paused or after a restart; the lender refuses."""
from support.allocation import quiet, start_pool
from support.dispatcher import policy, supervisor_for, wait_for
from support.gate import build, gate_world
from support.multi_ship import HoldState
from test_build_gate_borrow import LIMITS, GateLendableHoldState

from actors.dispatcher import Dispatcher
from hq.routes.operation_ships import _lent_with
from runtime.control import MoveMembers, RemoveMembers
from runtime.store import StateStore

LENDABLE = GateLendableHoldState().model_dump(mode="json")
POOL_SHIPS = ["SHIP-1", "SHIP-2", "SHIP-3"]


async def lent_gate(supervisor, *, batches: bool):
    """A running dispatcher with a pool of three, and a gate with two ships lent to it, paused: before its first
    batch (`batches` False) or once both ships are in one."""
    dispatcher = Dispatcher(supervisor, policy())
    await dispatcher.start()
    await quiet(supervisor, dispatcher)
    pool_id = await start_pool(dispatcher, POOL_SHIPS, template=LENDABLE)
    await quiet(supervisor, dispatcher)
    gate = build(ship=None, borrow=2, max_unit_price=LIMITS)
    supervisor.add(gate)
    await wait_for(lambda: supervisor.get(gate.actor_id).borrowed and
                   bool(supervisor.get(gate.actor_id).batches) is batches, limit=50_000)
    await supervisor.pause(gate.actor_id)
    return dispatcher, pool_id, gate.actor_id


def remove(gate_id, ships):
    return RemoveMembers(operation_id=gate_id, ships=ships)


async def test_an_idle_lent_ship_is_released_from_a_paused_gate_and_returns_to_its_pool():
    async with supervisor_for(gate_world(ships=3), StateStore.in_memory()) as supervisor:
        dispatcher, pool_id, gate_id = await lent_gate(supervisor, batches=False)
        assert supervisor.get(gate_id).paused and not supervisor.get(gate_id).batches
        result = await dispatcher.execute(remove(gate_id, ["SHIP-1"]))
        assert result.ok, result.error
        assert result.ships == ["SHIP-1"] and result.finishing == []
        await quiet(supervisor, dispatcher)
        gate, pool = supervisor.get(gate_id), supervisor.get(pool_id)
        assert gate.borrowed == ["SHIP-2"] and gate.paused
        assert "SHIP-1" in pool.ships and pool.lent == ["SHIP-2"]
        assert list(dispatcher._dispatcher_state().loans) == ["SHIP-2"]
        assert supervisor.leases.holders("ship:SHIP-1") != [gate_id]


async def test_the_lender_refuses_a_lent_ship_and_points_at_the_borrower():
    async with supervisor_for(gate_world(ships=3), StateStore.in_memory()) as supervisor:
        dispatcher, pool_id, gate_id = await lent_gate(supervisor, batches=False)
        result = await dispatcher.execute(RemoveMembers(operation_id=pool_id, ships=["SHIP-1"]))
        assert not result.ok and result.code == "ship_on_loan" and result.blocked_by == [gate_id]
        assert [(f.method, f.path, f.body) for f in result.fix] == [
            ("POST", f"/operations/{gate_id}/ships/remove", {"ships": ["SHIP-1"]})]
        moved = await dispatcher.execute(MoveMembers(operation_id=pool_id, ships=["SHIP-2"], to=gate_id))
        assert not moved.ok and moved.code == "ship_on_loan"
        assert sorted(dispatcher._dispatcher_state().loans) == ["SHIP-1", "SHIP-2"]


async def test_members_show_who_lent_a_ship_and_who_has_it():
    async with supervisor_for(gate_world(ships=3), StateStore.in_memory()) as supervisor:
        dispatcher, pool_id, gate_id = await lent_gate(supervisor, batches=False)
        ship = dispatcher.fleet_ship("SHIP-1")
        assert _lent_with(gate_id, ship) == {"lent_from": pool_id}
        assert _lent_with(pool_id, ship) == {"lent_to": gate_id}
        assert _lent_with(gate_id, dispatcher.fleet_ship("SHIP-3")) == {}
        roles = {m["ship"]: (m["role"], m["lent"]) for m in dispatcher.operation(gate_id)["ships"]}
        assert roles["SHIP-1"] == ("buyer", True)


async def test_a_ship_mid_batch_finishes_it_after_a_restart_then_returns_to_its_pool():
    store, server = StateStore.in_memory(), gate_world(ships=3)
    async with supervisor_for(server, store) as supervisor:
        dispatcher, pool_id, gate_id = await lent_gate(supervisor, batches=True)
        result = await dispatcher.execute(remove(gate_id, ["SHIP-1"]))
        assert result.ok, result.error
        assert result.finishing == ["SHIP-1"] and supervisor.get(gate_id).leaving == ["SHIP-1"]
        assert dispatcher._dispatcher_state().loans["SHIP-1"].released
    async with supervisor_for(server, store) as supervisor:  # restart: still paused, still on loan, still marked
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await quiet(supervisor, dispatcher)
        assert supervisor.get(gate_id).paused and supervisor.get(gate_id).leaving == ["SHIP-1"]
        assert dispatcher._dispatcher_state().loans["SHIP-1"].released
        await supervisor.resume(gate_id)
        await wait_for(lambda: "SHIP-1" not in dispatcher._dispatcher_state().loans, limit=200_000)
        await quiet(supervisor, dispatcher)
        assert "SHIP-1" in supervisor.get(pool_id).ships and "SHIP-1" not in supervisor.get(pool_id).lent
        assert supervisor.leases.holders("ship:SHIP-1") != [gate_id]


async def test_a_lent_ship_moves_on_to_another_operation_unless_it_is_mid_batch():
    async with supervisor_for(gate_world(ships=4), StateStore.in_memory()) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await quiet(supervisor, dispatcher)
        template = HoldState().model_dump(mode="json")
        other = await start_pool(dispatcher, ["SHIP-4"], template=template)
        pool_id = await start_pool(dispatcher, POOL_SHIPS, template=LENDABLE)
        await quiet(supervisor, dispatcher)
        gate = build(ship=None, borrow=2, max_unit_price=LIMITS)
        supervisor.add(gate)
        await wait_for(lambda: supervisor.get(gate.actor_id).borrowed and not supervisor.get(gate.actor_id).batches,
                       limit=50_000)
        await supervisor.pause(gate.actor_id)
        moved = await dispatcher.execute(MoveMembers(operation_id=gate.actor_id, ships=["SHIP-1"], to=other))
        assert moved.ok, moved.error
        await quiet(supervisor, dispatcher)
        assert "SHIP-1" in supervisor.get(other).ships and supervisor.get(pool_id).lent == ["SHIP-2"]
        assert sorted(dispatcher._dispatcher_state().loans) == ["SHIP-2"]
        await supervisor.resume(gate.actor_id)
        await wait_for(lambda: supervisor.get(gate.actor_id).batches, limit=50_000)
        await supervisor.pause(gate.actor_id)
        busy = await dispatcher.execute(MoveMembers(operation_id=gate.actor_id, ships=["SHIP-2"], to=other))
        assert not busy.ok and busy.code == "ship_busy_for_borrower"
        assert supervisor.get(gate.actor_id).borrowed == ["SHIP-2"]
