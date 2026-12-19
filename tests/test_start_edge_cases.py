"""Edge cases of starting an operation with `{buy}` entries: a crash between ordering and recording, the limit of
a gate left unset, and a first delivery that other ships' deliveries race."""
from types import SimpleNamespace

import pytest
from support.buy_and_hand import bought, dispatcher_state, until
from support.buy_ships import HAULER, Y2
from support.hq import running_hq
from support.trade import seed
from test_operations_buy import priced

from actors.build_gate import BuildGateState
from actors.dispatcher import Dispatcher
from actors.dispatcher.handover_records import _record
from actors.operations import LimitReached, PendingStart, check_kind_limits, check_limits
from runtime.control import StartOperation
from runtime.state import Status

BUY = {"type": HAULER, "shipyard": Y2}


class Crashed(Exception):
    pass


async def test_a_crash_right_after_an_order_is_created_still_lets_a_stop_cancel_it(monkeypatch):
    real = Dispatcher._order

    async def crash_after(self, command, *args, **kwargs):
        await real(self, command, *args, **kwargs)
        raise Crashed  # the order exists, nothing else was recorded
    monkeypatch.setattr(Dispatcher, "_order", crash_after)
    server = priced()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        body = {"kind": "trade", "ships": {"ship": [{"buy": BUY}]}}
        with pytest.raises(Crashed):
            await hq.dispatcher.execute(StartOperation(**body))
        [operation] = dispatcher_state(hq.dispatcher).starts
        [order] = [o["actor_id"] for o in hq.dispatcher.orders()]
        assert (await hq.http.delete(f"/operations/{operation}")).status_code == 200
        assert hq.supervisor.get(order).status is Status.CANCELLED
        assert operation not in dispatcher_state(hq.dispatcher).starts


async def test_an_order_left_unrecorded_by_a_crash_is_adopted_at_start(monkeypatch):
    real = Dispatcher._order

    async def crash_after(self, command, *args, **kwargs):
        await real(self, command, *args, **kwargs)
        raise Crashed
    monkeypatch.setattr(Dispatcher, "_order", crash_after)
    server = priced()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        with pytest.raises(Crashed):
            await hq.dispatcher.execute(StartOperation(kind="trade", ships={"ship": [{"buy": BUY}]}))
        [operation] = dispatcher_state(hq.dispatcher).starts
        [order] = [o["actor_id"] for o in hq.dispatcher.orders()]
        assert dispatcher_state(hq.dispatcher).starts[operation].orders == []
        await hq.dispatcher._adopt_orders()
        assert dispatcher_state(hq.dispatcher).starts[operation].orders == [order]
        assert dispatcher_state(hq.dispatcher).operation_orders[operation] == [order]
        await hq.dispatcher._adopt_orders()  # idempotent
        assert dispatcher_state(hq.dispatcher).starts[operation].orders == [order]


class Waypoints:
    def __init__(self, gates: dict[str, str]):
        self.gates = gates

    def waypoints(self, system):
        gate = self.gates.get(system)
        return SimpleNamespace(value=[SimpleNamespace(type="JUMP_GATE", symbol=gate)]) if gate else None


READER = Waypoints({"X1-A": "X1-A-G1", "X1-B": "X1-B-G1"})


def pending(system: str, **params) -> dict[str, PendingStart]:
    return {"p": PendingStart(kind="gate", params=params, system=system)}


def test_pending_gate_starts_in_different_systems_do_not_block_each_other():
    check_kind_limits("gate", lambda per: None, [], pending("X1-A"), "X1-B", READER)


def test_a_pending_gate_start_with_no_gate_blocks_the_same_gate_given_or_resolved():
    for value, system in ((None, "X1-A"), ("X1-A-G1", "X1-B")):
        with pytest.raises(LimitReached):
            check_kind_limits("gate", lambda per: value, [], pending("X1-A"), system, READER)


def test_a_running_gate_build_with_no_gate_yet_counts_for_its_systems_gate():
    running = [BuildGateState(ship="S1", system="X1-A", gate=None)]
    with pytest.raises(LimitReached):
        check_limits(BuildGateState(ship="S2", system="X1-B", gate="X1-A-G1"), running, None, READER)
    check_limits(BuildGateState(ship="S2", system="X1-B", gate=None), running, None, READER)


async def two_planned_deliveries(hq, server, monkeypatch):
    async def never(dispatcher, buyer):
        return None  # bought, not handed over: the test plans the deliveries itself
    monkeypatch.setattr(Dispatcher, "_hand_over_from", never)
    seed(hq.cache, server)
    body = {"kind": "trade", "ships": {"ship": [{"buy": {**BUY, "count": 2}}]}}
    operation = (await hq.http.post("/operations", json=body)).json()["id"]
    [order] = dispatcher_state(hq.dispatcher).starts[operation].orders
    await until(lambda: len(bought(server)) == 2 and len(hq.supervisor.get(order).ship_handovers()) == 2)
    d = hq.dispatcher
    records = [d._plan(order, h) for h in hq.supervisor.get(order).ship_handovers()]
    for record in records:  # both planned while the operation has no actor: each built its own job
        await d._change_dispatcher(lambda s, r=record: _record(s, r))
        await d._let_go(order, record.ship, None)
    assert all(r.job is not None and r.handed.to == "operation" for r in records)
    return operation, records


async def test_two_planned_first_deliveries_build_the_operation_once_and_the_other_ship_joins(monkeypatch):
    server = priced()
    async with running_hq(server) as hq:
        operation, records = await two_planned_deliveries(hq, server, monkeypatch)
        for record in records:
            await hq.dispatcher._deliver(record)
        pool = hq.supervisor.get(operation)
        assert sorted(pool.ships) == bought(server)
        assert dispatcher_state(hq.dispatcher).held == [] and dispatcher_state(hq.dispatcher).handovers == {}
        assert [r.id for r in dispatcher_state(hq.dispatcher).operations.values() if r.kind == "trade"] == [operation]


async def test_a_delivery_to_a_start_stopped_meanwhile_builds_nothing_and_holds_the_ship(monkeypatch):
    server = priced()
    async with running_hq(server) as hq:
        operation, records = await two_planned_deliveries(hq, server, monkeypatch)
        assert (await hq.http.delete(f"/operations/{operation}")).status_code == 200
        for record in records:
            await hq.dispatcher._deliver(record)
        assert hq.supervisor.get(operation) is None
        assert sorted(dispatcher_state(hq.dispatcher).held) == bought(server)


async def test_a_pending_start_with_no_orders_after_a_crash_places_them_again_at_start(monkeypatch):
    real = Dispatcher._order

    async def crash(self, command, *args, **kwargs):
        raise Crashed  # the record exists, no order was placed
    monkeypatch.setattr(Dispatcher, "_order", crash)
    server = priced()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        with pytest.raises(Crashed):
            await hq.dispatcher.execute(StartOperation(kind="trade", ships={"ship": [{"buy": BUY}]}))
        [operation] = dispatcher_state(hq.dispatcher).starts
        assert hq.dispatcher.orders() == []
        monkeypatch.setattr(Dispatcher, "_order", real)
        await hq.dispatcher._recover_starts()
        [order] = [o["actor_id"] for o in hq.dispatcher.orders()]
        assert dispatcher_state(hq.dispatcher).starts[operation].orders == [order]
        await hq.dispatcher._recover_starts()  # never doubled
        assert [o["actor_id"] for o in hq.dispatcher.orders()] == [order]


async def test_a_pending_start_whose_orders_are_all_gone_is_failed_at_start(monkeypatch):
    server = priced()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        operation = (await hq.http.post("/operations", json={"kind": "trade", "ships": {"ship": [{"buy": BUY}]}})
                     ).json()["id"]
        [order] = dispatcher_state(hq.dispatcher).starts[operation].orders
        await hq.supervisor.cancel(order)
        await hq.dispatcher._change_dispatcher(lambda d: d.starts.__setitem__(operation, d.starts[operation]))
        await hq.dispatcher._recover_starts()
        d = dispatcher_state(hq.dispatcher)
        assert operation not in d.starts and d.operations[operation].status.value == "failed"


async def test_a_pending_start_with_a_running_order_is_kept_at_start(monkeypatch):
    real = Dispatcher._order

    async def crash_after(self, command, *args, **kwargs):
        await real(self, command, *args, **kwargs)
        raise Crashed
    monkeypatch.setattr(Dispatcher, "_order", crash_after)
    server = priced()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        with pytest.raises(Crashed):
            await hq.dispatcher.execute(StartOperation(kind="trade", ships={"ship": [{"buy": BUY}]}))
        [operation] = dispatcher_state(hq.dispatcher).starts
        await hq.dispatcher._recover_starts()
        assert operation in dispatcher_state(hq.dispatcher).starts


def test_an_unresolved_unset_gate_matches_a_named_gate_of_its_system_both_ways():
    uncached = Waypoints({})
    with pytest.raises(LimitReached):  # pending unset, new one names the real gate
        check_kind_limits("gate", lambda per: "X1-A-G1", [], pending("X1-A"), "X1-A", uncached)
    running = [BuildGateState(ship="S1", system="X1-A", gate="X1-A-G1")]
    with pytest.raises(LimitReached):  # running names it, new one unset and unresolved
        check_limits(BuildGateState(ship="S2", system="X1-A", gate=None), running, None, uncached)
    check_limits(BuildGateState(ship="S2", system="X1-B", gate=None), running, None, uncached)
