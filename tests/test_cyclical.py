from enum import StrEnum
from typing import Literal

import pytest

from actors.cyclical import ConditionState, CyclicalState, Prepare, request_stop
from actors.deliver import DeliverContractState
from actors.sequence import SequenceActor, SequenceState
from actors.supply import BuyGoodState
from actors.travel import TravelState
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.actor import Actor, Outcome, StepContext
from runtime.parts import apply_to_parts, for_each_part, history, result_nodes
from runtime.state import Status
from runtime.store import StateStore

A1, S1, D4 = "X1-TEST-A1", "X1-TEST-S1", "X1-TEST-D4"


def world() -> FakeServer:
    """A1 (start) -- S1 (30, 0) exports IRON_ORE at 40 -- D4 (60, 0), where contract C1 (accepted) wants 20 of it."""
    server = FakeServer()
    server.add_waypoint(A1, 0, 0)
    server.add_waypoint(S1, 30, 0)
    server.add_waypoint(D4, 60, 0)
    server.add_good(S1, "IRON_ORE", "EXPORT", price=40, volume=15)
    server.add_ship("SHIP-1", A1)
    server.contract("C1", ("IRON_ORE", D4, 20), accepted=True)
    return server


def go(dest: str) -> TravelState:
    return TravelState(ship="", dest=dest, dock=True)  # docking waits for the landing


def buy_and_deliver(units: int = 20) -> SequenceState:
    return SequenceState(steps=[BuyGoodState(ship="", good="IRON_ORE", at=S1, units=units),
                                DeliverContractState(contract_id="C1", good="IRON_ORE")])


class CheckPhase(StrEnum):
    CHECK = "CHECK"


class CheckState(ConditionState):
    """A start condition decided by the test: fulfilled iff `holds`."""
    kind: Literal["test_check"] = "test_check"
    phase: CheckPhase = CheckPhase.CHECK
    holds: bool = True


async def check(s: CheckState, ctx: StepContext) -> Outcome:
    s.fulfilled = s.holds and not s.stop_requested
    return None


class Check(Actor[CheckState]):
    State = CheckState
    steps = {CheckPhase.CHECK: check}


# --- SequenceActor -------------------------------------------------------------------------------------------------

async def test_a_sequence_runs_its_steps_in_order_on_its_ship():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), buy_and_deliver().model_copy(update={"ship": "SHIP-1"}))
    assert final.status is Status.DONE, final.last_error
    assert [n.kind for n in final.results] == ["acquire_buy", "contract_deliver"] and final.cursor == 2
    assert final.results[1].dropped == 20 and server.snapshot()["contracts"]["C1"] == (True, False, [20])
    assert final.pending_parts() == [] and [n.kind for n in final.done_parts()] == ["acquire_buy", "contract_deliver"]


async def test_a_failed_step_fails_the_sequence():
    steps = [BuyGoodState(ship="", good="GOLD", at=S1, units=5), DeliverContractState(contract_id="C1", good="GOLD")]
    final, _ = await run_actor(world(), StateStore.in_memory(), SequenceState(ship="SHIP-1", steps=steps))
    assert final.status is Status.FAILED and "not for sale" in final.last_error and final.results == []


async def test_a_sequence_is_crash_safe():
    report = await assert_crash_safe(world, lambda: buy_and_deliver().model_copy(update={"ship": "SHIP-1"}))
    assert report.scenarios == 2 * report.reference_calls


def test_pending_steps_are_the_ones_not_started():
    seq = buy_and_deliver().model_copy(update={"ship": "SHIP-1"})
    assert [p.kind for p in seq.pending_parts()] == ["acquire_buy", "contract_deliver"]
    running = seq.model_copy(update={"sub": seq.build_step(0)})
    assert [p.kind for p in running.pending_parts()] == ["contract_deliver"]
    assert running.sub.ship == "SHIP-1" and running.sub.actor_id != seq.steps[0].actor_id
    assert SequenceActor.State is SequenceState


# --- CyclicalActor -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("prepare, where", [(Prepare.INIT, S1), (Prepare.RESET, D4), (Prepare.TERMINATE, A1)])
async def test_the_prepare_flag_picks_init_reset_or_terminate(prepare, where):
    server = world()
    server.ships["SHIP-1"].location, server.ships["SHIP-1"].status = D4 if prepare is Prepare.TERMINATE else A1, \
        "DOCKED"
    cycle = CyclicalState(ship="SHIP-1", prepare=prepare, init=go(S1), reset=go(D4), terminate=go(A1),
                          start=CheckState(), task=buy_and_deliver())
    final, _ = await run_actor(server, StateStore.in_memory(), cycle)
    assert final.status is Status.DONE, final.last_error
    kinds = [n.kind for n in final.results]
    if prepare is Prepare.TERMINATE:  # instead of the cycle: no condition, no task
        assert kinds == ["travel"] and not final.ran_task and server.ships["SHIP-1"].location == A1
        assert not server.ships["SHIP-1"].cargo
    else:
        assert kinds == ["travel", "test_check", "sequence"] and final.ran_task
        assert final.results[0].dest == where and server.snapshot()["contracts"]["C1"] == (True, False, [20])


async def test_every_part_may_be_none():
    final, calls = await run_actor(world(), StateStore.in_memory(), CyclicalState(ship="SHIP-1", prepare=Prepare.INIT))
    assert final.status is Status.DONE and final.results == [] and calls == 0
    only_task = CyclicalState(ship="SHIP-1", prepare=Prepare.INIT, task=buy_and_deliver())  # a source: no condition
    final, _ = await run_actor(world(), StateStore.in_memory(), only_task)
    assert final.ran_task and [n.kind for n in final.results] == ["sequence"]
    assert [n.kind for n in result_nodes(final)] == ["sequence", "acquire_buy", "contract_deliver"]
    assert [n.kind for n in history(final)] == ["sequence", "acquire_buy", "contract_deliver"]


async def test_an_unfulfilled_condition_skips_the_task():
    cycle = CyclicalState(ship="SHIP-1", reset=go(S1), start=CheckState(holds=False), task=buy_and_deliver())
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), cycle)
    assert final.status is Status.DONE and not final.ran_task
    assert [n.kind for n in final.results] == ["travel", "test_check"] and not server.ships["SHIP-1"].cargo


async def test_a_cycle_is_crash_safe():
    report = await assert_crash_safe(world, lambda: CyclicalState(ship="SHIP-1", prepare=Prepare.INIT, init=go(S1),
                                                                  start=CheckState(), task=buy_and_deliver()))
    assert report.scenarios == 2 * report.reference_calls


def test_pending_parts_and_stop():
    cycle = CyclicalState(ship="SHIP-1", init=go(S1), reset=go(D4), start=CheckState(), task=buy_and_deliver())
    assert [p.kind for p in cycle.pending_parts()] == ["travel", "travel", "test_check", "sequence"]
    kinds = sorted(n.kind for n in for_each_part(cycle))
    assert kinds == ["acquire_buy", "contract_deliver", "cyclical", "sequence", "test_check", "travel", "travel"]

    def cap(node):
        node.units = 5
    apply_to_parts(BuyGoodState, cap)(cycle)  # reaches the template inside the task's sequence
    assert cycle.task.steps[0].units == 5

    waiting = cycle.model_copy(deep=True, update={"phase": "STARTED"})
    waiting.sub = CheckState(ship="SHIP-1", awaiting_nudge=True)
    request_stop(waiting)
    assert waiting.stop_requested and waiting.sub.stop_requested and not waiting.sub.awaiting_nudge
    done = CyclicalState(ship="SHIP-1", status=Status.DONE)
    request_stop(done)
    assert not done.stop_requested
