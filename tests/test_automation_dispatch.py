"""What the rules do to idle ships: join, start, hold, their limits, and the same limit checks as `POST /operations`."""
import dataclasses

from support.allocation import allocation_world, quiet, start_pool
from support.dispatcher import B, wait_for

import actors.stay  # noqa: F401  (registers the stay job)
from actors.dispatcher import DispatcherPhase
from actors.dispatcher.policy import JoinChoice
from actors.operations import OPERATION_KINDS
from runtime.control import AddRule, SetAutomation
from runtime.leases import ship_lease

STAY = {"kind": "station", "params": {"waypoint": B, "stay": True}}


def rule(**fields) -> AddRule:
    return AddRule(rule=fields)


def states(dispatcher) -> dict[str, str]:
    return {s["symbol"]: s["state"] for s in dispatcher.fleet_ships()}


async def test_a_join_rule_adds_matching_idle_ships_up_to_its_member_limit():
    async with allocation_world() as (supervisor, dispatcher):
        pool = await start_pool(dispatcher, ["SHIP-1"])
        assert (await dispatcher.execute(rule(match={"ships": ["SHIP-2", "SHIP-3"]}, do={"join": {"operation": pool}},
                                              limits={"max_members": 2}))).ok
        await quiet(supervisor, dispatcher)
        assert sorted(supervisor.get(pool).ships) == ["SHIP-1", "SHIP-2"]
        assert states(dispatcher) == {"SHIP-1": "working", "SHIP-2": "working", "SHIP-3": "idle", "SHIP-4": "idle"}


async def test_a_join_by_kind_picks_an_operation_and_falls_back_to_else_start():
    async with allocation_world(ships=5) as (supervisor, dispatcher):
        a, b = await start_pool(dispatcher, ["SHIP-1"]), await start_pool(dispatcher, ["SHIP-2"])
        kind = supervisor.get(a).template.kind
        await dispatcher.execute(rule(id="j", match={"ships": ["SHIP-3"]}, do={"join": {"kind": kind}}))
        await quiet(supervisor, dispatcher)
        assert sorted(supervisor.get(a).ships + supervisor.get(b).ships) == ["SHIP-1", "SHIP-2", "SHIP-3"]
        assert (await dispatcher.execute(rule(match={"ships": ["SHIP-4"]}, do={
            "join": {"kind": "no_such_kind"}, "else_start": STAY}))).ok
        await wait_for(lambda: dispatcher.fleet_ship("SHIP-4")["state"] == "working")
        assert dispatcher.fleet_ship("SHIP-4")["operation_kind"] == "station"


async def test_a_hold_rule_keeps_its_ships_from_later_rules_and_shows_them_held():
    async with allocation_world() as (supervisor, dispatcher):
        await dispatcher.execute(rule(match={"ships": ["SHIP-4"]}, do={"hold": True}))
        await dispatcher.execute(rule(do={"start": STAY}, limits={"max_operations": 3}))
        await wait_for(lambda: sum(s == "working" for s in states(dispatcher).values()) == 3)
        await quiet(supervisor, dispatcher)
        assert states(dispatcher)["SHIP-4"] == "held" and dispatcher.fleet_ship("SHIP-4")["held_reason"] == "hold rule"


async def test_start_limits_of_the_rule_and_the_disabled_switch():
    async with allocation_world() as (supervisor, dispatcher):
        assert (await dispatcher.execute(SetAutomation(changes={"enabled": False}))).ok
        await dispatcher.execute(rule(id="r", do={"start": STAY}, limits={"max_per_hour": 2}))
        await quiet(supervisor, dispatcher)
        assert set(states(dispatcher).values()) == {"idle"}  # automation is off
        await dispatcher.execute(SetAutomation(changes={"enabled": True}))
        await wait_for(lambda: sum(s == "working" for s in states(dispatcher).values()) == 2)
        await quiet(supervisor, dispatcher)
        assert sum(s == "working" for s in states(dispatcher).values()) == 2  # two an hour, the others wait
        assert {o["origin"]["rule_id"] for o in dispatcher.operations()} == {"r"}
        await dispatcher.execute(rule(id="off", enabled=False, do={"start": STAY}))
        await quiet(supervisor, dispatcher)
        assert dispatcher.rule("off")["started"] == 0


async def test_a_rule_start_obeys_the_kind_limits_like_post_operations(monkeypatch):
    limited = dataclasses.replace(OPERATION_KINDS["station"], limits=({"code": "limit_one_running"},))
    monkeypatch.setitem(OPERATION_KINDS, "station", limited)
    async with allocation_world() as (supervisor, dispatcher):
        await dispatcher.execute(rule(do={"start": STAY}))
        await wait_for(lambda: any(s == "working" for s in states(dispatcher).values()))
        await quiet(supervisor, dispatcher)
        assert sum(s == "working" for s in states(dispatcher).values()) == 1  # one station operation, not four


async def test_a_join_that_already_happened_before_a_crash_is_not_a_failure():
    """START replays after a crash between the join and the dispatcher's own commit: no backoff, no second join."""
    async with allocation_world() as (supervisor, dispatcher):
        pool = await start_pool(dispatcher, ["SHIP-1", "SHIP-2"])
        await dispatcher.execute(SetAutomation(changes={"enabled": False}))
        choice = JoinChoice(ship="SHIP-2", operation=pool, role=None, rule="r")
        await supervisor.update(dispatcher.actor_id, lambda s: s.__dict__.update(
            phase=DispatcherPhase.START, pending_join=choice))
        await quiet(supervisor, dispatcher)
        assert supervisor.get(pool).ships == ["SHIP-1", "SHIP-2"] and not dispatcher._dispatcher_state().retry_after
        assert dispatcher._dispatcher_state().pending_join is None  # START ran
        assert pool in supervisor.leases.holders(ship_lease("SHIP-2"))
