"""Buy and hand over across crashes: the bought ship ends with its receiver or held, never idle, never two owners."""
import httpx
import pytest
from support.buy_and_hand import (
    STAY_A1,
    bought,
    dispatcher_state,
    holders,
    order,
    order_done,
    running,
    to_y2,
    until,
)
from support.buy_ships import A1, world
from support.dispatcher import settle

from actors.dispatcher import Dispatcher
from harness.crash import Crash, CrashingTransport, stored_claims
from harness.fake_server import FakeServer
from runtime.control import CancelActor
from runtime.state import Status
from runtime.store import StateStore


class DeadAfterCrash(CrashingTransport):
    """Once crashed, the process is dead: no later request reaches the server."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.crash_at is not None and self.count > self.crash_at:
            raise Crash("dead")
        return await super().handle_async_request(request)


async def run(server: FakeServer, store: StateStore, crash_at: int | None = None, mode: str = "before") -> int:
    """Order one drone (held) unless the store has the order, and run until everything has settled."""
    transport = DeadAfterCrash(server, crash_at, mode)
    async with running(server, store, transport) as (supervisor, dispatcher):
        if not dispatcher.orders(finished=True):
            assert (await dispatcher.execute(order(then={"hold": True}))).ok
        await settle(supervisor, dispatcher)
        await until(lambda: order_done(dispatcher))
        dispatcher.rescan()
        await settle(supervisor, dispatcher)
        assert dispatcher_state(dispatcher).held == bought(server)
    return transport.count


async def test_buy_and_hold_is_crash_safe_at_every_request():
    reference = world()
    calls = await run(reference, StateStore.in_memory())
    expected = reference.snapshot()
    for mode in ("before", "after"):
        for crash_at in range(calls):
            server, store = world(), StateStore.in_memory()
            where = f"crash {mode} request {crash_at}"
            with pytest.raises(Crash):
                await run(server, store, crash_at, mode)
            assert store.leases() == stored_claims(store), where
            await run(server, store)
            assert server.snapshot() == expected, where
            [ship] = bought(server)
            assert not to_y2(store, ship) and store.leases() == {}, where
            assert [s.status for s in store.load() if s.kind == "buy_ships"] == [Status.DONE], where


class _CrashOn:
    """Make `Dispatcher.<name>` raise Crash (the process dies) on its `nth` call."""

    def __init__(self, monkeypatch, name: str, nth: int):
        self.calls, self.crashed = 0, False
        original = getattr(Dispatcher, name)

        async def patched(dispatcher, *args):
            self.calls += 1
            if self.calls == nth:
                self.crashed = True
                raise Crash(f"crash in {name} #{nth}")
            return await original(dispatcher, *args)
        monkeypatch.setattr(Dispatcher, name, patched)


@pytest.mark.parametrize("name, nth", [
    ("_let_go", 1),  # recorded and held, the buyer still claims it
    ("_send", 1),  # the buyer let go: only the dispatcher's hold keeps it
    ("_let_go", 2),  # delivered, the buyer not told yet
    ("_change_dispatcher", 2),  # the buyer told, the record not dropped yet
])
async def test_a_handover_cut_short_by_a_crash_completes_after_the_restart(monkeypatch, name, nth):
    server, store = world(), StateStore.in_memory()
    crash = _CrashOn(monkeypatch, name, nth)
    async with running(server, store) as (supervisor, dispatcher):
        assert (await dispatcher.execute(order(then=STAY_A1))).ok
        await until(lambda: crash.crashed)
    assert store.leases() == stored_claims(store)
    monkeypatch.undo()
    async with running(server, store, settled=False) as (supervisor, dispatcher):
        await until(lambda: order_done(dispatcher) and supervisor.get(dispatcher.actor_id).ships)
        [ship] = bought(server)
        await until(lambda: server.ships[ship].location == A1 and server.ships[ship].status == "DOCKED")
        assert holders(supervisor, ship) == ["stay"] and ship not in dispatcher_state(dispatcher).held
        assert len([s for s in store.load() if s.kind == "stay" and s.ship == ship]) == 1
        assert dispatcher.orders(finished=True)[0]["bought"][0]["handed"]["to"] == "job"
        assert not to_y2(store, ship)


async def test_an_order_cancelled_before_handing_over_leaves_its_ships_held(monkeypatch):
    async def never(dispatcher, buyer):
        return None
    monkeypatch.setattr(Dispatcher, "_hand_over_from", never)
    server, store = world(), StateStore.in_memory()
    async with running(server, store) as (supervisor, dispatcher):
        result = await dispatcher.execute(order(then=STAY_A1))
        await until(lambda: str(supervisor.get(result.actor_id).phase) == "HAND")
        [ship] = bought(server)
        assert holders(supervisor, ship) == ["buy_ships"]
        assert (await dispatcher.execute(CancelActor(actor_id=result.actor_id))).ok
        await until(lambda: ship in dispatcher_state(dispatcher).held and not dispatcher_state(dispatcher).handovers)
        dispatcher.rescan()
        await settle(supervisor, dispatcher)
        assert ship in dispatcher_state(dispatcher).ships and not to_y2(store, ship)
        assert dispatcher.orders(finished=True)[0]["status"] == "CANCELLED"
