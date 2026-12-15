"""A target filled by a purchase, across crashes at every request: the ship ends in the operation exactly once, never
idle or with two owners, and only one purchase is ever open."""
import pytest
import support.multi_ship  # noqa: F401  (registers the test_pool_hold actor)
from support.allocation import HOLD
from support.buy_and_hand import bought, dispatcher_state, holders, running
from support.buy_ships import MINER, Y1, world
from support.crash_run import DeadAfterCrash, until_or_crash

from harness.crash import Crash, stored_claims
from harness.fake_server import FakeServer
from runtime.control import StartPool, UpdateOperation
from runtime.state import Status
from runtime.store import StateStore

TARGET = {"ships": 2, "buy": {"ship_type": MINER, "shipyard": Y1, "credit_reserve": 1_000}}
NEEDS_CARGO = {"min_cargo_capacity": 1}  # the probe SHIP-2 does not fit: the shortfall must be bought


def pools(supervisor) -> list:
    return [s for s in supervisor.running() if s.kind == "multi_ship"]


async def run(server: FakeServer, store: StateStore, crash_at: int | None = None, mode: str = "before") -> int:
    transport = DeadAfterCrash(server, crash_at, mode)
    async with running(server, store, transport, rules=(), settled=False) as (supervisor, dispatcher):
        await until_or_crash(supervisor, dispatcher, lambda: dispatcher_state(dispatcher).ships)  # the first scan
        if not dispatcher_state(dispatcher).targets and not bought(server):
            started = await dispatcher.execute(StartPool(template=HOLD, ships=["SHIP-1"], prerequisites=NEEDS_CARGO))
            assert started.ok and (await dispatcher.execute(
                UpdateOperation(operation_id=started.actor_id, target=TARGET))).ok
        await until_or_crash(supervisor, dispatcher, lambda: bought(server) and len(pools(supervisor)) == 1
                             and len(pools(supervisor)[0].ships) == 2 and not dispatcher_state(dispatcher).handovers)
        [ship] = bought(server)
        assert holders(supervisor, ship) == ["multi_ship", "test_pool_hold"]  # the pool and its copy
        assert dispatcher_state(dispatcher).held == []
        dispatcher.rescan()
        await until_or_crash(supervisor, dispatcher, lambda: not dispatcher_state(dispatcher).operation_orders)
    return transport.count


async def test_a_target_filled_by_purchase_is_crash_safe_at_every_request():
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
            assert server.snapshot() == expected and len(bought(server)) == 1, where
            assert [s.status for s in store.load() if s.kind == "buy_ships"] == [Status.DONE], where
