"""Releasing by `count` / `role` reaches lent ships after own ones; a release lowers the borrower's `borrow`."""
import pytest
from support.allocation import quiet
from support.dispatcher import supervisor_for
from support.gate import gate_world
from support.loans import lent_gate

from actors.extraction import ExtractionState, SiteSpec
from actors.multi_ship import AllocationError
from runtime.control import RemoveMembers
from runtime.state.members import NotEnoughShips
from runtime.store import StateStore


async def test_remove_by_count_takes_own_ships_first_then_lent_ones_and_ignores_release():
    async with supervisor_for(gate_world(ships=4), StateStore.in_memory()) as supervisor:
        dispatcher, pool_id, gate_id = await lent_gate(supervisor, batches=False)
        await supervisor.update(gate_id, lambda s: setattr(s, "buyers", ["SHIP-4"]))
        borrowed = list(supervisor.get(gate_id).borrowed)
        result = await dispatcher.execute(RemoveMembers(operation_id=gate_id, count=2, role="buyer", release=True))
        assert result.ok, result.error
        assert sorted(result.ships) == sorted(["SHIP-4", borrowed[0]])  # the own buyer, then a lent one
        await quiet(supervisor, dispatcher)
        gate = supervisor.get(gate_id)
        assert gate.borrowed == borrowed[1:] and gate.borrow == 1
        assert borrowed[0] in supervisor.get(pool_id).ships  # back to its lender, not just idle
        assert borrowed[0] not in dispatcher._dispatcher_state().held


async def test_a_count_beyond_own_and_lent_ships_is_refused():
    async with supervisor_for(gate_world(ships=3), StateStore.in_memory()) as supervisor:
        dispatcher, _, gate_id = await lent_gate(supervisor, batches=False)
        result = await dispatcher.execute(RemoveMembers(operation_id=gate_id, count=3))
        assert not result.ok and len(supervisor.get(gate_id).borrowed) == 2


async def test_borrow_never_falls_below_zero_and_a_loan_that_ends_by_itself_leaves_it():
    async with supervisor_for(gate_world(ships=3), StateStore.in_memory()) as supervisor:
        dispatcher, _, gate_id = await lent_gate(supervisor, batches=False)
        await supervisor.update(gate_id, lambda s: setattr(s, "borrow", 1))
        result = await dispatcher.execute(RemoveMembers(operation_id=gate_id, count=2))
        assert result.ok, result.error
        assert supervisor.get(gate_id).borrow == 0
        notes = [h["note"] for h in dispatcher.operation(gate_id)["history"] if h["event"] == "released"]
        assert len(notes) == 1 and "borrow 1 -> 0" in notes[0]
        await supervisor.cancel(gate_id)  # the borrower ending is the normal end of a loan
        await quiet(supervisor, dispatcher)
        assert dispatcher._dispatcher_state().loans == {}


def test_an_extraction_picks_its_own_ships_by_count_and_role():
    state = ExtractionState(sites=[SiteSpec(waypoint="X1-TEST-AST", extractors=["E1", "E2"], want_store=False)],
                            transports=["T1", "T2"], borrowed=["T2"])
    assert state.pick_members("extractor", None, 1) == ["E2"]  # newest first
    assert state.pick_members("transport", None, 1) == ["T1"]  # the lent one is the dispatcher's to pick
    with pytest.raises(AllocationError, match="role"):
        state.pick_members(None, None, 1)
    with pytest.raises(NotEnoughShips):
        state.pick_members("extractor", None, 3)
