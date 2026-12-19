"""The working copy of a step (`copy_state`): independent of the committed state at every depth."""
from enum import StrEnum
from typing import Literal

from actors.navigate import NavigateState
from harness.crash import run_actor
from harness.fake_server import FakeServer
from runtime.actor import Actor, Outcome, StepContext
from runtime.state import BaseState, Status
from runtime.state.copying import copy_state
from runtime.store import StateStore


class NestPhase(StrEnum):
    WORK = "WORK"


class NestState(BaseState):
    kind: Literal["test_nest"] = "test_nest"
    phase: NestPhase = NestPhase.WORK
    table: dict[str, list[int]] = {"a": [1, 2]}
    grid: list[list[str]] = [["x"], ["y"]]
    tags: set[str] = {"t"}
    pair: tuple[int, int] = (1, 2)


def test_copy_is_independent_at_every_depth():
    state = NestState(sub=NavigateState(ship="S", dest="X1-T-A"), spawned=[NestState()])
    work = copy_state(state)
    assert work == state and work is not state
    work.table["a"].append(3)
    work.grid[0].append("z")
    work.tags.add("u")
    work.sub.dest = "X1-T-B"
    work.spawned[0].table["a"].clear()
    work.spawned.append(NestState())
    assert state.table == {"a": [1, 2]} and state.grid == [["x"], ["y"]] and state.tags == {"t"}
    assert state.sub.dest == "X1-T-A" and len(state.spawned) == 1 and state.spawned[0].table == {"a": [1, 2]}
    assert NestState().table == {"a": [1, 2]}  # the class defaults too


def test_copy_keeps_fields_set_and_dumps_alike():
    state = NestState(table={"b": [5]})
    work = copy_state(state)
    assert work.model_fields_set == state.model_fields_set
    assert work.model_dump_json() == state.model_dump_json()


_calls = []


async def mutate_then_fail(s: NestState, ctx: StepContext) -> Outcome:
    s.table["a"].append(99)
    s.grid[1].append("boom")
    s.tags.add("dirty")
    s.sub = NavigateState(ship="S", dest="X1-T-A")
    _calls.append(1)
    if len(_calls) == 1:
        raise RuntimeError("boom")
    assert s.table == {"a": [1, 2, 99]} and s.grid == [["x"], ["y", "boom"]] and s.tags == {"t", "dirty"}
    s.sub = None
    return None


class Nest(Actor[NestState]):
    State = NestState
    steps = {NestPhase.WORK: mutate_then_fail}


async def test_failed_step_leaves_stored_and_committed_state_untouched():
    _calls.clear()
    store = StateStore.in_memory()
    final, _ = await run_actor(FakeServer(), store, NestState())
    assert len(_calls) == 2  # the retry saw the original nested values (its asserts), not the first attempt's
    assert final.status is Status.DONE
    assert store.get(final.actor_id).model_dump_json(exclude={"waiting_for"}) == final.model_dump_json(
        exclude={"waiting_for"})


def test_frozen_models_are_shared():
    from pydantic import BaseModel, ConfigDict

    class Rec(BaseModel):
        model_config = ConfigDict(frozen=True)
        x: int = 1

    rec = Rec()
    assert copy_state({"a": rec})["a"] is rec
