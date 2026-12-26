"""A gate buyer that cannot pay for the rest delivers what it has (actors/supply/credits.py `delivers_short`)."""
from support.gate import F53, GATE, SUPPLY, gate_world

from actors.construction import SupplyConstructionState
from actors.cyclical import Prepare
from actors.supply import BuyGoodState, DirectTradeSupplierState
from actors.supply.credits import delivers_short
from harness.crash import assert_crash_safe, run_actor
from runtime.budget import BudgetTag, ClaimKind
from runtime.state import Status
from runtime.store import StateStore

CREDITS = 3_500  # FAB_MATS cost 100: not the 40 units the batch wants
GATE_TAG = BudgetTag(kind=ClaimKind.GATE, ref=GATE, reason="gate FAB_MATS")


def world():
    return gate_world(credits=CREDITS)


def batch() -> DirectTradeSupplierState:
    return DirectTradeSupplierState(good="FAB_MATS", ship="SHIP-1", market=F53, units=40, pipeline=40,
                                    stop_above=125, budget=GATE_TAG, prepare=Prepare.INIT,
                                    dropoff=SupplyConstructionState(site=GATE, good="FAB_MATS"))


async def test_a_gate_buyer_delivers_what_it_could_afford():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), batch())
    assert final.status is Status.DONE, final.last_error
    assert 0 < final.acquired < 40 and (final.dropped, final.left) == (final.acquired, 0)
    assert server.snapshot()["construction"][GATE]["FAB_MATS"] == (60, 20 + final.acquired)
    assert server.calls.count(SUPPLY) == 1 and server.credits < 100


async def test_a_gate_buyer_delivering_short_is_crash_safe():
    report = await assert_crash_safe(world, batch, with_budget=True)
    assert report.scenarios == report.expected_scenarios


def test_only_a_gate_buyer_with_cargo_stops_short():
    def buyer(kind: ClaimKind | None, held: int) -> BuyGoodState:
        tag = None if kind is None else BudgetTag(kind=kind, ref="r")
        return BuyGoodState(ship="SHIP-1", good="FAB_MATS", at=F53, units=40, held=held, budget=tag)

    assert delivers_short(buyer(ClaimKind.GATE, 32))
    assert not delivers_short(buyer(ClaimKind.GATE, 0))  # nothing to deliver: it waits
    for kind in (ClaimKind.CONTRACT, ClaimKind.FEED, None):
        assert not delivers_short(buyer(kind, 32))
