from datetime import timedelta
from types import SimpleNamespace

from support.contract import S2, batches, order, terminations, trader, world

import actors.contract.batches as contract_batches
import actors.contract.state as contract_state
from actors.contract import FulfillContract, recently_infeasible
from actors.cyclical import Prepare
from harness.crash import assert_crash_safe, run_actor
from runtime.state import Status
from runtime.store import StateStore


async def test_one_trader_fills_the_contract_one_hold_at_a_time():
    server = world(units=70, ships=1)
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, order())
    assert final.status is Status.DONE, final.last_error
    assert (final.delivered, final.acquired, final.spawned_batches, final.earned) == (70, 70, 2, 5_000)
    assert server.snapshot()["contracts"]["C1"] == (True, True, [70])
    assert server.credits == 100_000 - 70 * 40 + 5_000  # not a unit more than needed
    assert sorted(b.units for b in batches(store, final)) == [30, 40]
    assert [(b.prepare, b.ship, b.status) for b in terminations(store, final)] == [
        (Prepare.TERMINATE, "SHIP-1", Status.DONE)]  # then the supplier winds down (no terminate part: nothing to do)
    assert store.leases() == {}


async def test_the_need_is_shared_over_idle_suppliers_and_never_overbought():
    server = world(units=70)
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, order(trader("SHIP-1"), trader("SHIP-2")))
    assert final.status is Status.DONE, final.last_error
    assert sorted((b.ship, b.units) for b in batches(store, final)) == [("SHIP-1", 35), ("SHIP-2", 35)]
    assert final.acquired == 70 and server.credits == 100_000 - 70 * 40 + 5_000


async def test_a_ship_shared_by_two_suppliers_runs_one_batch_at_a_time():
    server = world(units=30, ships=1)
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, order(trader(max_unit_price=10), trader()))
    assert final.status is Status.DONE, final.last_error
    assert [b.status for b in batches(store, final)] == [Status.FAILED, Status.DONE]  # too dear, then the other
    assert "above the limit 10" in final.problems[0]


async def test_a_supplier_is_given_up_after_failing_and_then_the_contract_fails():
    server = world(units=30, ships=1)
    final, _ = await run_actor(server, StateStore.in_memory(), order(trader(max_unit_price=10), max_failures=2))
    assert final.status is Status.FAILED and final.failed_permanently
    assert final.given_up == [0] and "no supplier left for IRON_ORE" in final.last_error
    assert recently_infeasible("C1") is not None
    assert server.snapshot()["contracts"]["C1"] == (True, False, [0])


async def test_a_good_without_a_supplier_a_missing_ship_or_an_open_offer_fails():
    final, _ = await run_actor(world(), StateStore.in_memory(), order(trader(good="COPPER_ORE", market=S2)))
    assert final.status is Status.FAILED and "no supplier left for IRON_ORE" in final.last_error
    final, _ = await run_actor(world(), StateStore.in_memory(), order(trader("NOPE")))
    assert final.status is Status.FAILED and "no ship NOPE" in final.last_error
    final, _ = await run_actor(world(accepted=False), StateStore.in_memory(), order())
    assert final.status is Status.FAILED and "is not accepted" in final.last_error


async def test_a_delivery_from_elsewhere_stops_the_flow():
    server = world(units=40, ships=1)
    seen = []

    def hook(call: str) -> None:  # while SHIP-1 flies to the market, 35 units arrive from elsewhere
        if call == "POST /my/ships/SHIP-1/navigate" and not seen:
            seen.append(call)
            server.contracts["C1"].terms[0].fulfilled = 35
    server.on_request = hook
    final, _ = await run_actor(server, StateStore.in_memory(), order(poll=timedelta(seconds=1)))
    assert final.status is Status.DONE, final.last_error
    assert server.contracts["C1"].fulfilled and final.delivered == 5  # the rest stays aboard (or was never bought)


def test_excess_flow_is_cut_from_the_running_batches():
    state = order(trader("SHIP-1"), trader("SHIP-2"))
    state.remaining, state.sampled = {"IRON_ORE": 10}, {"IRON_ORE": 50}
    state.batches = {"B1": contract_state.Batch(supplier=0, good="IRON_ORE"),
                     "B2": contract_state.Batch(supplier=1, good="IRON_ORE")}
    new, excess = contract_batches._plan(state, SimpleNamespace(cache=None))
    assert new == [] and excess == {"IRON_ORE": 40}

    class Supervisor:  # the live batches: B1 capped at 30, B2 at 20
        live = {"B1": trader("SHIP-1", units=30), "B2": trader("SHIP-2", units=20)}
        updates = []

        def get(self, actor_id):
            return self.live[actor_id]

        def update(self, actor_id, change):
            self.updates.append(actor_id)
            change(self.live[actor_id])
            return actor_id

    class Ctx:
        supervisor = Supervisor()
    assert contract_batches._cuts(state, Ctx(), excess) == ["B2", "B1"]  # the latest batch first
    assert (Supervisor.live["B1"].units, Supervisor.live["B2"].units) == (10, 0)


async def test_an_already_complete_contract_is_fulfilled_without_batches():
    server = world(units=10)
    server.contracts["C1"].terms[0].fulfilled = 10
    final, _ = await run_actor(server, StateStore.in_memory(), order())
    assert final.status is Status.DONE and server.contracts["C1"].fulfilled and final.spawned_batches == 0


def test_claims_the_contract_and_every_supplier_ship():
    assert order(trader("SHIP-1"), trader("SHIP-2")).tree_claims() == {"contract:C1", "ship:SHIP-1", "ship:SHIP-2"}
    assert FulfillContract.is_permanent(contract_state.ContractError("x"))


async def test_fulfilling_a_contract_is_crash_safe():
    report = await assert_crash_safe(lambda: world(units=70), lambda: order(trader("SHIP-1"), trader("SHIP-2")))
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 20
