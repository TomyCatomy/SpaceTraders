"""A handover whose receiver is stored RUNNING but not resumed yet waits for it, instead of holding the ship."""
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from support.allocation import start_pool
from support.buy_and_hand import bought, dispatcher_state, holders, order, order_done, running, until
from support.buy_ships import world

from actors.dispatcher import Dispatcher
from actors.dispatcher.handover import _Handovers
from harness.crash import Crash
from harness.fake_server import FakeServer
from runtime.store import StateStore
from runtime.supervisor import Supervisor


async def first_run(monkeypatch, name: str, nth: int) -> tuple[StateStore, str, FakeServer]:
    """Order a drone for a pool, and crash in `Dispatcher.<name>` (its `nth` call) or never serve the buyer."""
    calls = []
    original = getattr(Dispatcher, name)

    async def patched(dispatcher, *args):
        calls.append(1)
        if name == "_hand_over_from":
            return None  # the buyer is never served: its order is still waiting in HAND
        if len(calls) == nth:
            raise Crash(f"crash in {name}")
        return await original(dispatcher, *args)
    monkeypatch.setattr(Dispatcher, name, patched)
    server, store = world(), StateStore.in_memory()
    async with running(server, store) as (supervisor, dispatcher):
        pool = await start_pool(dispatcher, ["SHIP-2"])
        assert (await dispatcher.execute(order(then={"actor": pool}))).ok
        await until(lambda: bool(calls))
        await until(lambda: len(bought(server)) == 1)
    monkeypatch.undo()
    return store, pool, server


@pytest.mark.parametrize("name, nth", [
    ("_hand_over_from", 0),  # the buyer holds the ship, nothing recorded
    ("_send", 1),  # recorded and held, the buyer let go, not delivered
])
async def test_a_ship_waits_for_a_pool_not_resumed_yet(monkeypatch, name, nth):
    store, pool, server = await first_run(monkeypatch, name, nth)
    late: list = []
    original = Supervisor._resume

    def resume(supervisor, state):  # the pool is stored RUNNING but its task is not started yet
        if state.actor_id == pool:
            late.append(state)
            return False
        return original(supervisor, state)
    monkeypatch.setattr(Supervisor, "_resume", resume)
    async with running(server, store, settled=False) as (supervisor, dispatcher):
        monkeypatch.undo()
        for _ in range(2000):
            await asyncio.sleep(0)
        [ship] = bought(server)
        assert late and not supervisor.is_running(pool)
        assert ship not in supervisor.get(pool).ships and holders(supervisor, ship) != ["multi_ship"]
        assert not [o for o in dispatcher.orders(finished=True) if o["bought"][0]["handed"]]  # nothing "held"
        original(supervisor, late[0])  # the pool resumes
        await until(lambda: order_done(dispatcher))
        assert ship in supervisor.get(pool).ships and ship not in dispatcher_state(dispatcher).held
        assert dispatcher.orders(finished=True)[0]["bought"][0]["handed"]["to"] == "pool"


async def test_letting_go_of_a_finished_buyers_ship_takes_no_lease():
    supervisor, buyer = Mock(), Mock(finished=True)
    supervisor.update = AsyncMock(side_effect=lambda _id, change: change(buyer))
    await _Handovers._let_go(Mock(_supervisor=supervisor), "buyer", "SHIP-2", None)

    buyer.hand_over.assert_called_once_with("SHIP-2", None)
    supervisor.leases.lease.assert_not_called()
    supervisor.nudge.assert_called_once_with("buyer")
