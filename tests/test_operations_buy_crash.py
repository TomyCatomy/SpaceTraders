"""An operation started with only bought ships, across crashes at every request: the ship ends in the operation,
never idle, never with two owners, and the operation exists once."""
import asyncio

import httpx
import pytest
from support.buy_and_hand import bought, dispatcher_state, holders, order_done, running, to_y2, until
from support.buy_ships import A1, MINER, Y1, world

from harness.crash import Crash, CrashingTransport, stored_claims
from harness.fake_server import FakeServer
from runtime.control import StartOperation
from runtime.state import Status
from runtime.store import StateStore

START = StartOperation(kind="station", params={"waypoint": A1, "stay": True},
                       ships={"ship": [{"buy": {"type": MINER, "shipyard": Y1}}]})


class DeadAfterCrash(CrashingTransport):
    """Once crashed, the process is dead: no later request reaches the server."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.crash_at is not None and self.count > self.crash_at:
            raise Crash("dead")
        return await super().handle_async_request(request)


def stations(dispatcher) -> list:
    return [r for r in dispatcher_state(dispatcher).operations.values() if r.kind == "station"]


async def run(server: FakeServer, store: StateStore, crash_at: int | None = None, mode: str = "before") -> int:
    """Start the operation (unless the store has it) and run until the order is done and the ship is in it."""
    transport = DeadAfterCrash(server, crash_at, mode)
    async with running(server, store, transport, rules=(), settled=False) as (supervisor, dispatcher):
        if not stations(dispatcher):
            assert (await dispatcher.execute(START)).ok
        [record] = stations(dispatcher)
        await until_or_crash(supervisor, dispatcher, lambda: order_done(dispatcher) and supervisor.get(record.id)
                             and str(supervisor.get(record.id).phase) == "STAY")
        [ship] = bought(server)
        assert holders(supervisor, ship) == ["stay"] and dispatcher_state(dispatcher).held == []
        assert dispatcher_state(dispatcher).starts == {} and supervisor.get(record.id).ship == ship
    return transport.count


async def until_or_crash(supervisor, dispatcher, condition) -> None:
    """`until(condition)`, but raising what kills an actor (a Crash), as `settle` does."""
    poller = asyncio.ensure_future(until(condition))
    watcher = asyncio.ensure_future(supervisor.wait(dispatcher.actor_id))
    done, _ = await asyncio.wait({poller, watcher}, return_when=asyncio.FIRST_COMPLETED)
    for task in (poller, watcher):
        task.cancel()
    await asyncio.gather(poller, watcher, return_exceptions=True)
    (watcher if watcher in done else poller).result()


async def test_an_operation_bought_into_existence_is_crash_safe_at_every_request():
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
            assert not to_y2(store, ship), where
            assert [s.status for s in store.load() if s.kind == "buy_ships"] == [Status.DONE], where
            [stay] = [s for s in store.load() if s.kind == "stay"]
            assert stay.ship == ship and len(store.load(Status.RUNNING)) == 2, where  # the stay and the dispatcher
