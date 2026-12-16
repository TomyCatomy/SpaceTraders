"""An extraction carries a contract's good to the contract instead of selling it (a diversion, see diversion.py)."""
import pytest
from support.dispatcher import wait_for
from support.extraction import A1, LATER, T0, extraction, seeded_cache, world
from support.sell_here import GM, sell_here_world, selling_here
from support.sell_here_cache import sell_here_cache

from actors.extraction import ExtractionState
from actors.extraction.diversion import Diversion, free, lapse, learn_delivery, reserve
from harness.crash import assert_crash_safe, make_api, run_actor
from runtime.actor import StepContext
from runtime.state import DiversionItem, DiversionRequest, Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

OP = "EX1"


def claim(good="IRON_ORE", units=8, holder=OP, until=T0 + LATER * 24, **kw) -> Diversion:
    return Diversion(holder=holder, contract_id="C1", good=good, units=units, until=until, **kw)


def contract_world(good="IRON_ORE", dest=A1, units=8):
    server = world()
    server.contract("C1", (good, dest, units), accepted=True)
    return server


def delivered(server) -> int:
    return server.contracts["C1"].terms[0].fulfilled


async def test_a_transport_delivers_the_diverted_good_to_the_contract_and_sells_the_rest():
    server = contract_world()
    state = extraction(actor_id=OP, diversions=[claim()])
    final, _ = await run_actor(server, StateStore.in_memory(), state, cache=seeded_cache)
    assert final.status is Status.DONE, final.last_error
    assert delivered(server) == 8
    [d] = final.diversions
    assert (d.delivered, d.reserved) == (8, {}) and d.outstanding(T0) == 0
    assert final.sold == {"IRON_ORE": 4, "COPPER_ORE": 4}  # 12 iron mined: 8 went to the contract


async def test_the_claim_is_capped_at_the_units_assigned_and_other_goods_are_sold_as_usual():
    server = contract_world(units=50)
    final, _ = await run_actor(server, StateStore.in_memory(), extraction(actor_id=OP, diversions=[claim(units=3)]),
                               cache=seeded_cache)
    assert delivered(server) == 3 and final.sold == {"IRON_ORE": 9, "COPPER_ORE": 4}


async def test_without_a_claim_nothing_changes():
    server = contract_world()
    final, _ = await run_actor(server, StateStore.in_memory(), extraction(actor_id=OP), cache=seeded_cache)
    assert delivered(server) == 0 and final.sold == {"IRON_ORE": 12, "COPPER_ORE": 4}


async def test_a_self_selling_extractor_delivers_the_diverted_good_before_selling_here():
    server = sell_here_world()
    server.contract("C1", ("HYDROCARBON", GM, 6), accepted=True)
    state = selling_here(actor_id=OP, diversions=[claim("HYDROCARBON", 6)])
    final, _ = await run_actor(server, StateStore.in_memory(), state, cache=sell_here_cache)
    assert final.status is Status.DONE, final.last_error
    assert delivered(server) > 0 and final.diversions[0].delivered == delivered(server) <= 6


def test_units_are_reserved_per_leg_and_freed_when_it_ends():
    state = extraction(capacity={"T1": 16, "T2": 16}, diversions=[claim(units=20)])
    d = reserve(state, "T1", T0)
    assert d.reserved == {"T1": 16} and d.open_units(T0) == 4
    assert reserve(state, "T2", T0).reserved == {"T1": 16, "T2": 4}
    assert reserve(state, "T3", T0) is None  # nothing open: T3's capacity is unknown anyway
    free(state, "T1")
    assert d.reserved == {"T2": 4} and d.outstanding(T0) == 20


def test_the_claim_counts_what_is_still_owed_until_it_lapses():
    state = extraction(diversions=[claim(units=20, delivered=5)])
    assert state.diverted_outstanding("C1", T0) == {"IRON_ORE": 15}
    assert state.diverted_outstanding("OTHER", T0) == {}
    assert state.diverted_outstanding("C1", T0 + LATER * 25) == {"IRON_ORE": 0}  # the window is over
    state.release_diversion(OP)
    assert state.diverted_outstanding("C1", T0) == {}


def test_a_claim_is_taken_once_and_only_by_the_operation_asked():
    state = extraction(actor_id=OP)
    request = DiversionRequest(holder="PLAN", contract_id="C1", items=[])
    item = DiversionItem(op_id=OP, good="IRON_ORE", units=8, until=T0 + LATER)
    assert state.claim_diversion(request, item) and state.claim_diversion(request, item)
    assert len(state.diversions) == 1 and state.diversions[0].holder == "PLAN"
    assert not state.claim_diversion(request, item.model_copy(update={"op_id": "OTHER"}))
    state.status = Status.DONE
    assert not state.claim_diversion(request, item.model_copy(update={"good": "COPPER_ORE"}))


class Holders:
    """The supervisor's view of the claim holders, for `lapse`."""
    def __init__(self, alive: set[str]):
        self.alive = alive

    def get(self, actor_id):
        return ExtractionState(sites=[], actor_id=actor_id) if actor_id in self.alive else None


class Ctx:
    def __init__(self, alive: set[str], now=T0):
        self.supervisor, self.clock = Holders(alive), type("Clock", (), {"now": lambda self: now})()


def test_a_claim_lapses_with_its_window_or_when_its_holder_ended_but_not_while_a_leg_carries_it():
    state = extraction(diversions=[claim(holder="A", until=T0 + LATER), claim(holder="B", good="X")])
    lapse(state, Ctx({"A"}))
    assert [d.holder for d in state.diversions] == ["A"]  # B is gone
    lapse(state, Ctx({"A"}, T0 + LATER * 2))
    assert state.diversions == []
    held = extraction(diversions=[claim(holder="A", until=T0 + LATER, reserved={"T1": 4})])
    lapse(held, Ctx({"A"}, T0 + LATER * 2))
    assert len(held.diversions) == 1  # a leg still holds units: it delivers them first


def test_a_finished_delivery_adds_to_the_claim():
    from actors.deliver import DeliverContractState
    state = extraction(diversions=[claim(), claim("COPPER_ORE")])
    learn_delivery(state, DeliverContractState(ship="T1", contract_id="C1", good="IRON_ORE", dropped=5))
    assert [d.delivered for d in state.diversions] == [5, 0]


def without_leftover_mining(snapshot: dict) -> dict:
    """The game state but for the miner's hold. A lost extract response is not counted in the measured yield rate, so
    the transport (whose trips take longer with a delivery) leaves a little later and the miner mines one more cycle
    meanwhile (one more leg, so one more stored actor): units left aboard, sold by a later cycle, with the contract
    and every sale unchanged."""
    return {**snapshot, "cargo": {ship: held for ship, held in snapshot["cargo"].items() if ship != "M1"}}


@pytest.mark.slow
async def test_an_extraction_with_a_diversion_is_crash_safe():
    report = await assert_crash_safe(contract_world, lambda: extraction(actor_id=OP, diversions=[claim()]),
                                     cache=seeded_cache, compare=without_leftover_mining,
                                     extra_actors=1)
    assert report.scenarios == report.expected_scenarios and report.reference_calls > 10


@pytest.mark.slow
async def test_a_self_selling_extraction_with_a_diversion_is_crash_safe():
    def make_world():
        server = sell_here_world()
        server.contract("C1", ("HYDROCARBON", GM, 6), accepted=True)
        return server
    await assert_crash_safe(make_world, lambda: selling_here(actor_id=OP, diversions=[claim("HYDROCARBON", 6)]),
                            cache=sell_here_cache)


async def test_a_claim_made_while_a_transport_waits_for_its_load_goes_into_that_leg():
    server, store = contract_world(), StateStore.in_memory()
    state = extraction(actor_id=OP)
    ctx = StepContext(make_api(server.transport()), server.clock, cache=seeded_cache(store))
    async with Supervisor(ctx, store) as supervisor:
        supervisor.add(state)
        await wait_for(lambda: _leg_of(supervisor, store, "T1") is not None)
        assert _leg_of(supervisor, store, "T1").task.kind == "sell_cargo"
        request = DiversionRequest(holder=OP, contract_id="C1", items=[])
        item = DiversionItem(op_id=OP, good="IRON_ORE", units=6, until=T0 + LATER * 24)
        await supervisor.update(OP, lambda s: s.claim_diversion(request, item))
        supervisor.nudge(OP)
        await wait_for(lambda: _leg_of(supervisor, store, "T1").task.kind == "sequence")
        await wait_for(lambda: supervisor.get(OP).diversions[0].reserved == {"T1": 6})
        final = await supervisor.wait(OP)
    assert final.status is Status.DONE and delivered(server) == 6 and final.diversions[0].delivered == 6


def _leg_of(supervisor, store, ship: str):
    legs = [store.get(c) for c in store.children_of(OP)]
    return next((leg for leg in legs if leg is not None and leg.ship == ship and not leg.finished), None)
