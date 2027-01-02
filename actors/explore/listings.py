"""Listings: read what unclaimed systems' markets export and import (no ship needed), one request at a steady pace,
in the background."""
from datetime import timedelta
from enum import StrEnum
from typing import Literal

from actors.fetch import FetchMarketState
from actors.jump import system_of
from actors.travel import STATIC_MAX_AGE
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import BaseState, Status, finished_sub


class ListingsPhase(StrEnum):
    READ = "READ"
    SAW = "SAW"


class ListingsState(BaseState):
    kind: Literal["explore_listings"] = "explore_listings"
    phase: ListingsPhase = ListingsPhase.READ
    markets: list[str]
    every: timedelta  # from one read to the next
    done: int = 0
    failed: list[str] = []


async def read(s: ListingsState, ctx: StepContext) -> Outcome:
    if s.done >= len(s.markets):
        return None
    market = s.markets[s.done]
    order = FetchMarketState(system=system_of(market), waypoint=market, max_age=STATIC_MAX_AGE)
    return Call(order, then=ListingsPhase.SAW)


async def saw(s: ListingsState, ctx: StepContext) -> Outcome:
    if finished_sub(s, FetchMarketState, allow_failed=True).status is not Status.DONE:
        s.failed.append(s.markets[s.done])
    s.done += 1
    s.busy_until = ctx.clock.now() + s.every
    return ListingsPhase.READ


class Listings(Actor[ListingsState]):
    State = ListingsState
    steps = {ListingsPhase.READ: read, ListingsPhase.SAW: saw}
    priority = Priority.BACKGROUND

    @staticmethod
    async def reconcile(s: ListingsState, ctx: StepContext) -> None:
        """Reads only: nothing to read back."""

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)
