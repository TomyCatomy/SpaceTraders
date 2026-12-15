"""An operation started with only bought ships, across crashes at every request: the ship ends in the operation,
never idle, never with two owners, and the operation exists once."""
import pytest
from support.buy_and_hand import bought, dispatcher_state, holders, order_done, running, to_y2
from support.buy_ships import A1, MINER, Y1, world
from support.crash_run import DeadAfterCrash, until_or_crash

from harness.crash import Crash, stored_claims
from harness.fake_server import FakeServer
from runtime.control import StartOperation
from runtime.state import Status
from runtime.store import StateStore

START = StartOperation(kind="station", params={"waypoint": A1, "stay": True},
                       ships={"ship": [{"buy": {"type": MINER, "shipyard": Y1}}]})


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
