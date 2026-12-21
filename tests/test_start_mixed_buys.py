"""An operation started with buy entries of different ship types or yards: the orders are placed one after
another, the first delivered ship builds the operation, the others join it; a crash neither doubles nor skips one."""
import pytest
from support.buy_and_hand import bought, dispatcher_state, until
from support.drone_world import DIGGER, DRONE, drone_world
from support.extraction import A1, AST, GAS, seed
from support.hq import running_hq

from actors.dispatcher import Dispatcher
from actors.operations import make_plan
from runtime.control import StartOperation

ENTRIES = [{"buy": {"type": t, "site": s, "mode": m, "shipyard": A1}}
           for t, s, m in ((DRONE, GAS, "SIPHON"), (DIGGER, AST, "MINE"))]
BODY = {"kind": "extraction", "ships": {"extractor": ENTRIES}}


class Crashed(Exception):
    pass


def running_orders(hq) -> list[str]:
    return [o["actor_id"] for o in hq.dispatcher.orders()]


async def finished(hq, operation: str, server) -> None:
    await until(lambda: (a := hq.supervisor.get(operation)) is not None and len(a.members()) == 2)
    await until(lambda: not dispatcher_state(hq.dispatcher).handovers and not running_orders(hq)
                and not dispatcher_state(hq.dispatcher).order_queues)
    assert len(bought(server)) == 2 and dispatcher_state(hq.dispatcher).held == []
    assert [o["status"] for o in hq.dispatcher.orders(finished=True)] == ["DONE", "DONE"]  # one per type


async def test_buy_entries_for_two_ship_types_are_ordered_one_after_another():
    server = drone_world()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        response = await hq.http.post("/operations", json=BODY)
        assert response.status_code == 201, response.text
        operation = response.json()["id"]
        assert len(running_orders(hq)) == 1  # the second type waits for the first
        assert len(dispatcher_state(hq.dispatcher).order_queues[operation]) == 1
        await finished(hq, operation, server)
        assert {s["waypoint"] for s in (await hq.http.get(f"/operations/{operation}/sites")).json()} == {GAS, AST}


def test_a_start_may_buy_a_transport_with_its_extractor_and_orders_the_extractor_first():
    entries = [{"buy": {"type": "SHIP_LIGHT_SHUTTLE", "shipyard": A1}}, ENTRIES[0]]
    body = StartOperation(kind="extraction", ships={"transport": entries[:1], "extractor": entries[1:]})
    plan = make_plan(body)
    assert [b.role for b in plan.buys] == ["extractor", "transport"]


async def test_a_crash_after_the_first_order_is_placed_neither_doubles_nor_skips_one(monkeypatch):
    real = Dispatcher._order

    async def crash_after(self, command, *args, **kwargs):
        await real(self, command, *args, **kwargs)
        raise Crashed  # the order exists, the queue still lists it
    monkeypatch.setattr(Dispatcher, "_order", crash_after)
    server = drone_world()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        with pytest.raises(Crashed):
            await hq.dispatcher.execute(StartOperation(**BODY))
        [operation] = dispatcher_state(hq.dispatcher).starts
        [order] = running_orders(hq)
        monkeypatch.setattr(Dispatcher, "_order", real)
        await hq.dispatcher._recover_starts()
        assert running_orders(hq) == [order]  # not doubled
        assert dispatcher_state(hq.dispatcher).starts[operation].orders == [order]
        await finished(hq, operation, server)  # the second one follows: not skipped


async def test_a_crash_before_the_first_order_is_placed_places_it_at_start(monkeypatch):
    real = Dispatcher._order

    async def crash(self, command, *args, **kwargs):
        raise Crashed
    monkeypatch.setattr(Dispatcher, "_order", crash)
    server = drone_world()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        with pytest.raises(Crashed):
            await hq.dispatcher.execute(StartOperation(**BODY))
        [operation] = dispatcher_state(hq.dispatcher).starts
        assert running_orders(hq) == []
        monkeypatch.setattr(Dispatcher, "_order", real)
        await hq.dispatcher._recover_starts()
        assert len(running_orders(hq)) == 1
        await finished(hq, operation, server)


async def test_a_crash_between_two_orders_places_the_next_one_at_start(monkeypatch):
    server = drone_world()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        real = Dispatcher._order
        calls = []

        async def second_crashes(self, command, *args, **kwargs):
            calls.append(command.ship_type)
            if len(calls) == 2:
                raise Crashed
            return await real(self, command, *args, **kwargs)
        monkeypatch.setattr(Dispatcher, "_order", second_crashes)
        operation = (await hq.http.post("/operations", json=BODY)).json()["id"]
        await until(lambda: len(calls) == 2)
        monkeypatch.setattr(Dispatcher, "_order", real)
        await until(lambda: not running_orders(hq))
        await hq.dispatcher._recover_starts()
        await finished(hq, operation, server)
