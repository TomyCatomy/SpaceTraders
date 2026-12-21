"""A contract plan diverts an extraction operation of another system: its transport jumps over and back."""
from support.allocation import quiet
from support.contract_diversion import patient, started
from support.contract_xsys import AST, OP, PLAN, running_op, supervisor_for, the_plan, xsys_world
from support.dispatcher import wait_for
from support.jump import G1, G2, seed_gates

from actors.contract_plan.xsys import route_between
from actors.deliver import DeliverContractState
from actors.jump import JumpLink
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore


def ended(supervisor, actor_id: str) -> bool:
    state = supervisor.get(actor_id)
    return state is None or state.finished


async def run_plan(server, returns=False, **plan):
    store = StateStore.in_memory()
    patient(server.clock)
    async with supervisor_for(server, store) as supervisor:
        supervisor.add(running_op())
        dispatcher = await started(server, store, supervisor)
        await quiet(supervisor, dispatcher)
        supervisor.add(the_plan(**plan))
        await wait_for(lambda: ended(supervisor, PLAN), limit=900_000)
        if returns:
            await wait_for(lambda: [j[0] for j in server.jumps].count("TRANS") >= 2, limit=900_000)
        final, extraction = supervisor.get(PLAN), supervisor.get(OP)
        await supervisor.cancel(OP)
        return final, extraction.model_copy(deep=True)


async def test_an_operation_in_another_system_delivers_across_the_jump_and_returns():
    server = xsys_world()
    final, extraction = await run_plan(server, returns=True)
    assert final.status is Status.DONE, final.last_error
    [good] = final.sourcing.goods
    assert good.choices, good
    [choice] = good.choices
    assert choice.op_id == OP and choice.cross and choice.via == [G1] and choice.back == [G2]
    assert choice.opportunity_cost < good.buy_cost and good.buy_units == 0
    assert server.contracts["C1"].fulfilled and "POST /my/ships/SHIP-1/purchase" not in server.calls
    assert [j for j in server.jumps if j[0] == "TRANS"][:2] == [("TRANS", G2, G1), ("TRANS", G1, G2)]
    assert server.ships["TRANS"].location.startswith("X1-NB") and extraction.diversions == []


async def test_dear_jumps_make_the_plan_buy_instead():
    server = xsys_world(price=200)  # buying 12 units costs 2,400, the round trip's ANTIMATTER alone 10,000
    final, extraction = await run_plan(server)
    assert final.status is Status.DONE and server.contracts["C1"].fulfilled
    [good] = final.sourcing.goods
    assert good.choices == [] and good.buy_units == 12 and good.reason.startswith("buy only")
    assert server.jumps == [] and extraction.diversions == []


async def test_extraction_never_skips_the_other_system():
    final, _ = await run_plan(xsys_world(), extraction="never")
    assert final.sourcing.goods[0].choices == [] and final.sourcing.goods[0].reason.endswith("extraction is off")


def carrying() -> FakeServer:
    """TRANS waits at the asteroid with 12 IRON_ORE; the contract wants 12 at A1 in the other system."""
    server = xsys_world()
    ship = server.ships["TRANS"]
    ship.location, ship.status, ship.cargo = AST, "IN_ORBIT", {"IRON_ORE": 12}
    return server


def crossing() -> DeliverContractState:
    return DeliverContractState(ship="TRANS", contract_id="C1", good="IRON_ORE", max_units=12, allow_jump=True,
                                via=[G1], back=[G2])


async def test_the_drop_off_jumps_delivers_and_returns_to_where_it_started():
    server = carrying()
    server.contracts["C1"].accepted = True
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, crossing(), cache=lambda s: seed_gates(SqlFetchCache(s.engine), server))
    assert final.status is Status.DONE, final.last_error
    assert server.contracts["C1"].terms[0].fulfilled == 12 and final.dropped == 12 and final.home == AST
    assert server.jumps == [("TRANS", G2, G1), ("TRANS", G1, G2)]
    assert server.ships["TRANS"].destination == AST  # flying home


async def test_the_crossing_drop_off_is_crash_safe():
    def world() -> FakeServer:
        server = carrying()
        server.contracts["C1"].accepted = True
        return server
    report = await assert_crash_safe(world, crossing, cache=lambda s: seed_gates(SqlFetchCache(s.engine), world()))
    assert report.scenarios == report.expected_scenarios and report.reference_calls > 10


def test_a_route_of_two_jumps_lists_the_gates_both_ways():
    links = [JumpLink(origin="X1-A-G", dest="X1-B-G"), JumpLink(origin="X1-B-G", dest="X1-C-G"),
             JumpLink(origin="X1-C-G", dest="X1-B-G"), JumpLink(origin="X1-B-G", dest="X1-A-G")]
    route = route_between(links, "X1-A", "X1-C")
    assert route.via == ["X1-B-G", "X1-C-G"] and route.return_via == ["X1-B-G", "X1-A-G"]
    assert route.jump_cost == 4 * 5000 and route_between(links, "X1-A", "X1-Z") is None
