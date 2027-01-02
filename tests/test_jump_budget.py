"""JumpTo asks the budget: it waits at its gate while the money is another budget's, and is crash-safe."""
from datetime import timedelta

from support.jump import G1, G2, T0, two_systems

from actors.jump import JumpState
from harness.crash import assert_crash_safe, make_api, run_actor
from runtime.actor import StepContext
from runtime.budget import Budget, BudgetSpec, ClaimKind, Route
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

JUMPS = Route(kind=ClaimKind.JUMP)


def at_gate(credits: int = 100_000, status: str = "DOCKED"):
    server = two_systems(credits=credits)
    ship = server.ships["SHIP-1"]
    ship.location, ship.status = G1, status
    return server


async def test_a_jump_with_a_budget_is_paid_and_leaves_no_claim():
    server, store = at_gate(), StateStore.in_memory()
    final, _ = await run_actor(server, store, JumpState(ship="SHIP-1", gate=G2), with_budget=True)
    assert final.status is Status.DONE, final.last_error
    assert server.jumps and Budget(store.engine, server.clock).claims() == []


async def test_it_waits_at_its_gate_for_money_another_budget_holds_and_jumps_once_that_is_free():
    server, store = at_gate(credits=8_000), StateStore.in_memory()
    budget = Budget(store.engine, server.clock)
    budget.define(BudgetSpec(name="held", target=5_000, funding=5))
    handle = server.handle

    def released_later(request):
        if server.clock.now() >= T0 + timedelta(seconds=600):
            budget.remove("held")
        return handle(request)

    server.handle = released_later
    ctx = StepContext(make_api(server.transport()), server.clock, budget=budget)
    state = JumpState(ship="SHIP-1", gate=G2)
    async with Supervisor(ctx, store) as supervisor:
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE, final.last_error
    assert server.clock.now() >= T0 + timedelta(seconds=600) and len(server.jumps) == 1
    assert budget.claims() == []


async def test_a_route_sends_the_jump_to_its_budget():
    server, store = at_gate(credits=8_000), StateStore.in_memory()
    budget = Budget(store.engine, server.clock)
    budget.define(BudgetSpec(name="held", target=3_000, funding=5))
    budget.define(BudgetSpec(name="expansion", target=5_000, routes=[JUMPS]))
    assert budget.room("jump:x", ClaimKind.JUMP, 8_000) == 5_000
    assert budget.room("ship:x", ClaimKind.SHIP, 8_000) == 0


async def test_a_jump_is_paid_out_of_an_allowance_once():
    server, store = at_gate(), StateStore.in_memory()
    budget = Budget(store.engine, server.clock)
    route = Route(kind=ClaimKind.JUMP, key_prefix="jump:probe:")
    budget.define(BudgetSpec(name="explore", target=50_000, refill_seconds=36_000, priority=3, routes=[route]))
    ctx = StepContext(make_api(server.transport()), server.clock, budget=budget)
    state = JumpState(ship="SHIP-1", gate=G2)
    state.hauls = False
    server.ships["SHIP-1"].cargo_capacity = 0
    async with Supervisor(ctx, store) as supervisor:
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE, final.last_error
    assert budget.listed()[0].balance == 50_000 - final.antimatter


async def test_a_budgeted_jump_is_crash_safe():
    report = await assert_crash_safe(lambda: at_gate(), lambda: JumpState(ship="SHIP-1", gate=G2), with_budget=True)
    assert report.reference_calls == 4
