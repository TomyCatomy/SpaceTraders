"""A wait-any node keeps the children that finish while it is busy elsewhere (in a `Call`) until a step takes them."""
from enum import StrEnum
from typing import Literal

from support.spawn import world

from actors.fetch import FetchShipState
from actors.navigate import NavigateState
from harness.crash import assert_crash_safe, run_actor
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.state import BaseState, Status, finished_sub, newly_finished_children, running_children
from runtime.store import StateStore


class DetourPhase(StrEnum):
    SEND = "SEND"
    LOOK = "LOOK"  # first after a child finished: reads something, never looks at the children
    SAW = "SAW"
    TAKE = "TAKE"


class DetourState(BaseState):
    kind: Literal["test_detour"] = "test_detour"
    phase: DetourPhase = DetourPhase.SEND
    arrivals: list[str] = []


async def send(s: DetourState, ctx: StepContext) -> Outcome:
    legs = [NavigateState(ship="SHIP-1", dest="X1-TEST-B2"), NavigateState(ship="SHIP-2", dest="X1-TEST-C3")]
    return Spawn(legs, then=DetourPhase.LOOK, wait="any")


async def look(s: DetourState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship="SHIP-1"), then=DetourPhase.SAW)


async def saw(s: DetourState, ctx: StepContext) -> Outcome:
    finished_sub(s, FetchShipState)
    return DetourPhase.TAKE


async def take(s: DetourState, ctx: StepContext) -> Outcome:
    s.arrivals += [hop.ship for hop in newly_finished_children(s, NavigateState)]
    return DetourPhase.LOOK if running_children(s) else None


class Detour(Actor[DetourState]):
    State = DetourState
    steps = {DetourPhase.SEND: send, DetourPhase.LOOK: look, DetourPhase.SAW: saw, DetourPhase.TAKE: take}


async def test_a_child_that_finishes_during_a_call_is_not_lost():
    final, _ = await run_actor(world(), StateStore.in_memory(), DetourState())
    assert final.status is Status.DONE, final.last_error
    assert sorted(final.arrivals) == ["SHIP-1", "SHIP-2"] and final.children == []


async def test_taking_children_after_a_call_is_crash_safe():
    report = await assert_crash_safe(world, DetourState)
    assert report.scenarios > 0
