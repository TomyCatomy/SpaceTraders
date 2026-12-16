"""supply_market with source=extract: a running extraction operation's transport sells the units at the market."""
from support.allocation import quiet
from support.contract_diversion import (
    OP,
    PLAN,
    contract_world,
    patient,
    running_extraction,
    started,
    supervisor_with_cache,
)
from support.dispatcher import wait_for
from support.extraction import A1, B1

from actors.supply_market import SupplyPlanState
from runtime.state import Status
from runtime.store import StateStore


def the_plan(**kwargs) -> SupplyPlanState:
    kwargs = {"ship": "SHIP-1", "market": A1, "good": "IRON_ORE", "units": 6, "source": "extract", "borrow": 0,
              **kwargs}
    return SupplyPlanState(actor_id=PLAN, **kwargs)


def ended(supervisor, actor_id: str) -> bool:
    state = supervisor.get(actor_id)
    return state is None or state.finished


async def run_plan(server, **kwargs):
    store = StateStore.in_memory()
    patient(server.clock)
    async with supervisor_with_cache(server, store) as supervisor:
        supervisor.add(running_extraction())
        dispatcher = await started(server, store, supervisor)
        await quiet(supervisor, dispatcher)
        supervisor.add(the_plan(**kwargs))
        await wait_for(lambda: ended(supervisor, PLAN), limit=600_000)
        final, extraction = supervisor.get(PLAN), supervisor.get(OP)
        await supervisor.cancel(OP)
        return final, extraction.model_copy(deep=True)


async def test_extract_sells_the_operations_yield_at_the_market_and_buys_nothing():
    server = contract_world()
    final, extraction = await run_plan(server)
    assert final.status is Status.DONE, final.last_error
    assert final.fulfilled and final.sold == 6 and final.reason is None
    assert final.diversion.granted == [OP] and extraction.diversions == []  # released when the operation ended
    assert "POST /my/ships/SHIP-1/purchase" not in server.calls and not any(f[0] == "SHIP-1" for f in server.flights)
    sold = [call for call in server.calls if call.endswith("/sell")]
    assert sold and server.waypoints[A1].goods["IRON_ORE"].sell_price > 0
    assert final.sourcing.goods[0].buy_units == 0 and final.sourcing.mode == "only"


async def test_extract_fails_without_a_running_extraction_that_yields_the_good():
    server = contract_world()
    store = StateStore.in_memory()
    async with supervisor_with_cache(server, store) as supervisor:
        supervisor.add(the_plan(good="GOLD_ORE", market=B1))
        await wait_for(lambda: ended(supervisor, PLAN), limit=600_000)
        assert supervisor.get(PLAN).status is Status.FAILED
        assert "no running extraction yields GOLD_ORE" in supervisor.get(PLAN).last_error
