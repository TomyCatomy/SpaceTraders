"""A contract plan diverts a running extraction operation's output instead of (or besides) buying."""
import pytest
from support.allocation import quiet
from support.contract_diversion import (
    OP,
    PLAN,
    contract_world,
    patient,
    running_extraction,
    started,
    supervisor_with_cache,
    the_plan,
)
from support.dispatcher import wait_for

from actors.contract import ContractState
from actors.contract_plan.phase import PlanPhase
from actors.contract_plan.sourcing_models import Choice, GoodSourcing, Sourcing
from harness.crash import assert_crash_safe
from runtime.state import Status
from runtime.store import StateStore


def ended(supervisor, actor_id: str) -> bool:
    state = supervisor.get(actor_id)
    return state is None or state.finished


async def run_plan(server, plan_kwargs=None, extraction_kwargs=None, units=None):
    """The plan and the extraction side by side under one dispatcher; returns the plan's final state and the
    extraction's, after the plan ended."""
    store = StateStore.in_memory()
    patient(server.clock)
    async with supervisor_with_cache(server, store) as supervisor:
        supervisor.add(running_extraction(**(extraction_kwargs or {})))
        dispatcher = await started(server, store, supervisor)
        await quiet(supervisor, dispatcher)
        supervisor.add(the_plan(**(plan_kwargs or {})))
        await wait_for(lambda: ended(supervisor, PLAN), limit=600_000)
        final, extraction = supervisor.get(PLAN), supervisor.get(OP)
        await supervisor.cancel(OP)
        return final, extraction.model_copy(deep=True), store.leases()


async def test_a_plan_diverts_the_extraction_and_buys_nothing():
    server = contract_world(units=6)
    final, extraction, _ = await run_plan(server)
    assert final.status is Status.DONE, final.last_error
    assert server.contracts["C1"].fulfilled and "POST /my/ships/SHIP-1/purchase" not in server.calls
    [good] = final.sourcing.goods
    assert good.buy_units == 0 and [(c.op_id, c.units) for c in good.choices] == [(OP, 6)]
    assert good.choices[0].opportunity_cost < good.buy_cost  # the rule: cheaper to divert than to buy
    assert final.diversion.granted == [OP] and final.diversion.done and final.acquired == 0
    assert extraction.diversions == []  # released when the contract ended
    assert server.ships["SHIP-1"].location == "X1-TEST-A1" and not any(f[0] == "SHIP-1" for f in server.flights)
    assert server.contracts["C1"].terms[0].fulfilled == 6  # all of it came from the operation's transport


async def test_a_dear_operation_is_left_alone_and_the_plan_buys():
    server = contract_world(price=20)  # buying is cheaper than what the operation would give up
    final, extraction, _ = await run_plan(server)
    assert final.status is Status.DONE and server.contracts["C1"].fulfilled
    [good] = final.sourcing.goods
    assert good.choices == [] and good.buy_units == 20 and good.reason.startswith("buy only")
    assert "POST /my/ships/SHIP-1/purchase" in server.calls and extraction.diversions == []
    assert not final.diversion.granted and final.phase != PlanPhase.DIVERT


async def test_extraction_never_buys_only():
    server = contract_world()
    final, extraction, _ = await run_plan(server, {"extraction": "never"})
    assert final.status is Status.DONE and server.contracts["C1"].fulfilled
    assert final.sourcing.goods[0].reason == "buy only: extraction is off" and extraction.diversions == []
    assert "POST /my/ships/SHIP-1/purchase" in server.calls


async def test_a_slow_operation_supplements_and_the_contract_buys_the_rest_without_over_buying():
    server = contract_world(seller=(150, 0))  # a trip long enough for extraction to beat part of it
    final, _, _ = await run_plan(server)  # the operation yields about 0.03 units/s of iron: 9 of 20 in the window
    assert final.status is Status.DONE and server.contracts["C1"].fulfilled
    [good] = final.sourcing.goods
    diverted = sum(c.units for c in good.choices)
    assert 0 < diverted < 20 and good.buy_units == 20 - diverted and "bought as well" in good.reason
    assert final.acquired <= 20 and server.contracts["C1"].terms[0].fulfilled == 20


async def test_a_restart_after_the_haul_started_keeps_the_claims_and_finishes_the_contract():
    server, store = contract_world(), StateStore.in_memory()
    patient(server.clock)
    async with supervisor_with_cache(server, store) as supervisor:
        supervisor.add(running_extraction())
        dispatcher = await started(server, store, supervisor)
        await quiet(supervisor, dispatcher)
        supervisor.add(the_plan())
        await wait_for(lambda: isinstance(supervisor.get(PLAN).sub, ContractState), limit=600_000)
    assert store.get(OP).diversions and store.get(PLAN).sub.diverted == [OP]
    async with supervisor_with_cache(server, store) as supervisor:
        dispatcher = await started(server, store, supervisor)
        await wait_for(lambda: ended(supervisor, PLAN), limit=600_000)
        assert supervisor.get(PLAN).status is Status.DONE and server.contracts["C1"].fulfilled
        await supervisor.cancel(OP)


def with_a_ghost() -> Sourcing:
    choice = Choice(op_id="GHOST", units=10, seconds=100, opportunity_cost=1)
    return Sourcing(mode="auto", goods=[GoodSourcing(good="IRON_ORE", units=20, buy_units=10, choices=[choice],
                                                     window_seconds=600)])


@pytest.mark.slow
async def test_a_plan_asking_for_a_diversion_is_crash_safe():
    # Nobody answers (no dispatcher, the operation does not exist): the plan waits, lets go and buys everything.
    report = await assert_crash_safe(contract_world, lambda: the_plan(sourcing=with_a_ghost()))
    assert report.scenarios == report.expected_scenarios and report.reference_calls > 10
