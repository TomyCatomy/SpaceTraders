"""A trade whose credits are spent by others: the cash never exceeds them, and a refused purchase (4600) is planned
again instead of failing the actor."""
from support.trade import order, seed, world

from actors.multi_ship import MultiShipState
from actors.multi_ship.actor import _copy_ended
from actors.trade.budget import claim_key, refresh_cash
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.budget import Budget, ClaimKind
from runtime.cache import SqlFetchCache
from runtime.clock import FakeClock
from runtime.state import Status
from runtime.store import StateStore


class SpentElsewhere(FakeServer):
    """Someone else spends all but 300 credits just before the first purchase arrives."""
    refused = False

    def _purchase(self, ship, body):
        if not self.refused:
            self.refused, self.credits = True, 300
        return super()._purchase(ship, body)


def spent_elsewhere() -> FakeServer:
    server = world()
    server.__class__ = SpentElsewhere  # a class, not a patched method: the crash replay copies the world
    return server


def trader():
    return order(min_profit=1, lean_margin=None, burn=False)


def cache(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine), world())


def test_a_reservation_beyond_the_credits_is_not_cash():
    clock = FakeClock()
    budget = Budget(StateStore.in_memory().engine, clock)
    state = order()
    budget.ask(claim_key(state), ClaimKind.TRADE, 100_000, need=80_000)
    state.credits = 40_000
    refresh_cash(state, StepContext(None, clock, budget=budget))
    assert state.cash == 40_000


async def test_a_refused_purchase_is_planned_again_with_the_credits_left():
    server, store = spent_elsewhere(), StateStore.in_memory()
    final, _ = await run_actor(server, store, trader(), cache=cache, with_budget=True)
    assert final.status is Status.DONE, final.last_error
    assert final.rounds_done == 1 and 0 < final.bought <= 6  # what 300 credits buy at 50


def outcome(snapshot: dict) -> tuple:
    """Where the ship ends and what it still holds: a resumed run may keep the plan and buy a unit more."""
    return snapshot["cargo"], snapshot["ships"]["SHIP-1"][:2]


async def test_a_refused_purchase_is_crash_safe():
    report = await assert_crash_safe(spent_elsewhere, trader, cache=cache, with_budget=True, compare=outcome)
    assert report.scenarios == report.expected_scenarios


def test_a_pool_runs_a_copy_again_that_failed_for_lack_of_credits():
    now = FakeClock().now()
    for code, rerun in ((4600, True), (4601, False)):
        child = order()
        child.status, child.error_code = Status.FAILED, code
        pool = MultiShipState(template=order(), ships=["SHIP-1"], running={"SHIP-1": child.actor_id})
        _copy_ended(pool, child, now)
        assert (("SHIP-1" in pool.reruns), ("SHIP-1" in pool.outcomes)) == (rerun, not rerun)
