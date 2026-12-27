"""What a step gets (StepContext) and what it returns: a phase, Call, Spawn or None."""
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Literal, TypeVar

from runtime.clock import Clock
from runtime.state import BaseState

if TYPE_CHECKING:
    from client.client import Client
    from runtime.budget import Budget
    from runtime.fetch_cache import FetchCache
    from runtime.supervisor import Supervisor
    from runtime.trade_settings import TradeSettings


S = TypeVar("S", bound=BaseState)


@dataclass
class Call:
    """Step outcome: run `child` as a sub-actor, then continue this actor at phase `then`."""
    child: BaseState
    then: StrEnum


@dataclass
class Spawn:
    """
    Step outcome: run `children` as parallel top-level actors. `wait="all"`: continue at `then` when all have
    finished. `wait="any"`: continue at `then` whenever any child (these or ones still running from earlier spawns)
    has finished, or `busy_until` has passed.
    """
    children: list[BaseState]
    then: StrEnum
    wait: Literal["all", "any"] = "all"


Outcome = StrEnum | Call | Spawn | None


@dataclass
class StepContext:
    api: "Client"
    clock: Clock
    supervisor: "Supervisor | None" = None  # set by the Supervisor; needed for Spawn
    cache: "FetchCache | None" = None  # consulted and filled by the fetch actors (actors/fetch.py); None: no cache
    budget: "Budget | None" = None  # the one owner of the credits (runtime/budget/); None: spenders keep local floors
    trade_settings: "TradeSettings | None" = None  # None: the defaults
    errands: Any = None  # the timed reads' `Board` (actors/timed_reads/); None: no probe is ever sent on an errand
    # actors/market_rank/ `RankStore`: HQ ranks the market reads, so lasting probes read what they are given
    # (actors/scout/ranked.py) and the exploration keeps the stations' probes. None: they are not ranked.
    ranked: Any = None
    # Extra wait after `busy_until`. Arrival and cooldown times come from the server's clock but are waited out on
    # ours, which was measured 0.5-1 s ahead; without a margin the next step can reach the server too early.
    wait_margin: timedelta = timedelta(seconds=1)

    def __post_init__(self) -> None:
        if (bind := getattr(self.cache, "bind_clock", None)) is not None:
            bind(self.clock, self.wait_margin)  # it serves ships as of this clock: ended flights read IN_ORBIT


Step = Callable[[Any, StepContext], Awaitable[Outcome]]
