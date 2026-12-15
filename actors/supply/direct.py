"""DirectTradeSupplier: one cyclical actor whose task buys the good and drops it off."""
from enum import StrEnum
from typing import Any, Literal

from pydantic import SerializeAsAny, field_validator

from actors.cyclical import CyclicalState, Prepare
from actors.sequence import SequenceState
from actors.supply.acquire import DropOffState, SupplyError
from actors.supply.buy import BuyGoodState
from actors.supply.supplier import SupplierState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.parts import for_each_part, load_state, result_nodes
from runtime.state import BaseState, finished_sub


class TradePhase(StrEnum):
    START = "START"
    DONE_CYCLE = "DONE_CYCLE"


class DirectTradeSupplierState(SupplierState):
    """One ship, one cyclical actor: its task buys the good at `market`, then drops it off. Its other parts are
    whatever whoever builds the supplier gives (`init`, `reset`, `terminate`; None: skipped)."""
    kind: Literal["direct_trade_supply"] = "direct_trade_supply"
    phase: TradePhase = TradePhase.START

    ship: str
    market: str
    max_unit_price: int | None = None
    stop_above: int | None = None  # BuyGoodState.stop_above: stop buying once the fresh price is above it
    # A soft limit (`soft_limit`): the buyer takes turns and re-reads the price per lot (BuyGoodState.paced) but never
    # stops on price, and the consumer holds no units back for it.
    pace_above: int | None = None
    completes: bool = False  # BuyGoodState.completes (set by the contract on the batch that covers all it needs)
    credit_floor: int = 0  # BuyGoodState.credit_floor: its buyer never spends below this many credits
    init: SerializeAsAny[BaseState] | None = None
    reset: SerializeAsAny[BaseState] | None = None
    terminate: SerializeAsAny[BaseState] | None = None

    spent: int = 0
    cycle: SerializeAsAny[CyclicalState] | None = None  # the ship's cyclical actor, once finished

    @field_validator("cycle", "init", "reset", "terminate", mode="before")
    @classmethod
    def _load_cycle(cls, value: Any) -> Any:
        return load_state(value)

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}

    def done_parts(self) -> list[BaseState]:
        return [self.cycle] if self.cycle is not None else []

    def ships(self) -> list[str]:
        return [self.ship]

    def capacity(self, holds: dict[str, int]) -> int:
        return holds.get(self.ship, 0)

    def price_limit(self) -> tuple[str, int] | None:
        limits = [limit for limit in (self.max_unit_price, self.stop_above) if limit is not None]
        if not limits and self.pace_above is not None:
            limits = [self.pace_above]
        return (self.market, min(limits)) if limits else None

    def soft_limit(self) -> bool:
        return self.max_unit_price is None and self.stop_above is None and self.pace_above is not None

    def cut(self, units: int) -> None:
        self.units = units
        buying = [n for n in for_each_part(self) if isinstance(n, BuyGoodState)]  # running, or not started yet
        for node in buying:
            node.units = min(node.units, units)
        if buying or self.phase is TradePhase.START:
            self.pipeline = min(self.pipeline, units)


async def trade_start(s: DirectTradeSupplierState, ctx: StepContext) -> Outcome:
    parts = {"init": s.init, "reset": s.reset, "terminate": s.terminate}
    if s.prepare is Prepare.TERMINATE:  # no more work: only the ship's terminate part
        s.pipeline = 0
        return Call(CyclicalState(ship=s.ship, prepare=s.prepare, **parts), then=TradePhase.DONE_CYCLE)
    s.pipeline = s.units
    if s.units <= 0:
        return None
    if s.dropoff is None:
        raise SupplyError("no drop-off: the consumer sets one on every batch")
    return Call(CyclicalState(ship=s.ship, prepare=s.prepare, task=_buy_and_drop(s), **parts),
                then=TradePhase.DONE_CYCLE)


def _buy_and_drop(s: DirectTradeSupplierState) -> SequenceState:
    buy = BuyGoodState(ship=s.ship, good=s.good, at=s.market, units=s.units, max_unit_price=s.max_unit_price,
                       stop_above=s.stop_above, paced=s.pace_above is not None, credit_floor=s.credit_floor,
                       completes=s.completes, burn=s.burn, time_value=s.time_value)
    drop = s.dropoff.model_copy(deep=True, update={"ship": s.ship, "good": s.good})
    return SequenceState(ship=s.ship, steps=[buy, drop])


async def trade_done_cycle(s: DirectTradeSupplierState, ctx: StepContext) -> Outcome:
    cycle = s.cycle = finished_sub(s, CyclicalState)
    for node in result_nodes(cycle):
        if isinstance(node, BuyGoodState):
            s.acquired, s.spent, s.left = node.gained, node.spent, node.held
        elif isinstance(node, DropOffState):
            s.dropped += node.dropped
            s.left = node.cargo.get(s.good, 0)
    s.pipeline = 0
    return None


class DirectTradeSupplier(Actor[DirectTradeSupplierState]):
    State = DirectTradeSupplierState
    steps = {
        TradePhase.START: trade_start,
        TradePhase.DONE_CYCLE: trade_done_cycle,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, SupplyError) or is_permanent_error(error)
