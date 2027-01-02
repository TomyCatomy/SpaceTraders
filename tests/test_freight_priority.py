"""A large-hold trade asks ahead of the small traders, from the step after its hold is known."""
from enum import StrEnum
from typing import Literal

from actors.trade.actor import TradeRoute
from actors.trade.state import TradeState
from client.scheduler import Priority, request_priority
from runtime.actor import Actor, ActorRunner, Outcome, StepContext
from runtime.clock import FakeClock
from runtime.db import memory_engine
from runtime.state import BaseState, Status
from runtime.store import StateStore


class Phase(StrEnum):
    LOOK = "LOOK"
    ASK = "ASK"


class HoldState(BaseState):
    kind: Literal["test_freight_hold"] = "test_freight_hold"
    phase: Phase = Phase.LOOK
    hold: int = 0
    asked_at: list[int] = []


async def look(s: HoldState, ctx: StepContext) -> Outcome:
    s.asked_at.append(request_priority.get())
    s.hold = 490
    return Phase.ASK


async def ask(s: HoldState, ctx: StepContext) -> Outcome:
    s.asked_at.append(request_priority.get())
    return None


class Hold(Actor[HoldState]):
    State = HoldState
    steps = {Phase.LOOK: look, Phase.ASK: ask}
    priority = Priority.INCOME

    @classmethod
    def priority_for(cls, state: HoldState) -> int:
        return Priority.AHEAD if state.hold else cls.priority


async def test_the_runner_asks_the_priority_before_every_step():
    ctx = StepContext(api=None, clock=FakeClock())
    final = await ActorRunner(HoldState(), ctx, StateStore(memory_engine())).run()
    assert final.status is Status.DONE, final.last_error
    assert final.asked_at == [Priority.INCOME, Priority.AHEAD]


def test_only_large_holds_trade_as_freight():
    def priority(capacity: int) -> int:
        return TradeRoute.priority_for(TradeState(ship="S-1", cargo_capacity=capacity))

    assert [priority(c) for c in (0, 40, 80, 490)] == [Priority.INCOME, Priority.INCOME,
                                                       Priority.AHEAD, Priority.AHEAD]
