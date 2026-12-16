"""SupplyHaulState: FulfillContract's haul with a market as its target. It sells instead of delivering, counts what it
sold from its own batches (and from the operations that carried units for it), and keeps the loss cap."""
from typing import ClassVar, Literal

from actors.contract import ContractState
from actors.contract.state import ContractPhase
from actors.market_drop import SaleLot, SellAtMarketState
from actors.supply import DirectTradeSupplierState
from actors.supply_market.loss import buy_limit, ledger_loss, sell_price
from runtime.actor import Outcome, StepContext
from runtime.cache import system_of
from runtime.leases import contract_lease
from runtime.parts import result_nodes
from runtime.state import Status
from runtime.writeback import ledger_holder

MAX_LOTS = 200  # the sale lots kept on the haul (the newest)
PRICED_OUT = 2  # batches in a row that found the price above the buy limit and bought nothing: it stops
LIVE = ("max_unit_price", "max_loss_per_unit", "max_total_loss")  # read again from the plan every round


class SupplyHaulState(ContractState):
    kind: Literal["supply_haul"] = "supply_haul"  # `contract_id` is the plan's own key, there is no contract
    remembers_infeasible: ClassVar[bool] = False
    progress_ignores: ClassVar[frozenset[str]] = ContractState.progress_ignores | {"stop_price", "loss"}

    market: str
    good: str
    units: int  # the total to sell at the market
    max_unit_price: int | None = None
    max_loss_per_unit: int = 0
    max_total_loss: int | None = None
    fuel_per_unit: float = 0.0  # CRUISE fuel per unit of a trip seller -> market, in credits (margin.py)

    diverted_done: dict[str, int] = {}  # operation -> units it sold at the market for us (the most seen)
    stop_price: int | None = None  # the dearest price a buyer may pay now (loss.py), None: the market's is unknown
    loss: int | None = None  # as last measured from the ledger
    idle_batches: int = 0  # batches in a row that bought nothing under the buy limit
    reason: str | None = None  # why it ended before every unit was sold
    lots: list[SaleLot] = []  # what each sale got: the market's price as our selling moves it

    def read_target(self) -> Outcome:
        return ContractPhase.SAW_CONTRACT  # there is nothing to read: the haul counts its own sales

    def see_target(self, ctx: StepContext) -> None:
        self._sync(ctx)
        left = max(0, self.units - self.delivered - sum(self.diverted_done.values()))
        self.remaining, self.fulfilled = {self.good: left}, left == 0
        if self.fulfilled:
            return
        reader = getattr(ctx.cache, "reader", None)
        self.loss = ledger_loss(reader, _root(ctx, self), self.good)
        if self.max_total_loss is not None and self.loss is not None and self.loss > self.max_total_loss:
            self._stop(f"loss cap: lost {self.loss} credits, more than max_total_loss {self.max_total_loss}")
        price = sell_price(reader, self.market, self.good, system_of(self.market))
        self.stop_price = buy_limit(price, self.max_loss_per_unit, self.fuel_per_unit)
        for supplier in self.suppliers:
            if isinstance(supplier, DirectTradeSupplierState):
                supplier.stop_above, supplier.max_unit_price = self.stop_price, self.max_unit_price

    def dropoff_for(self, good: str) -> SellAtMarketState:
        return SellAtMarketState(market=self.market, good=good, burn=self.burn, time_value=self.time_value)

    def batch_done(self, batch: DirectTradeSupplierState, info) -> None:
        for node in result_nodes(batch.cycle) if batch.cycle is not None else []:
            if isinstance(node, SellAtMarketState):
                self.lots = [*self.lots, *node.lots][-MAX_LOTS:]
                self.earned += node.earned
        priced_out = batch.status is Status.DONE and batch.acquired == 0 and batch.dropped == 0 \
            and self.stop_price is not None
        self.idle_batches = self.idle_batches + 1 if priced_out else 0
        if self.idle_batches >= PRICED_OUT:
            self._stop(self._priced_out())

    def note_diverted(self, op_id: str, live) -> None:
        self.diverted_done[op_id] = max(self.diverted_done.get(op_id, 0), live.diverted_delivered(self.contract_id))

    def blocked(self) -> bool:
        if self.stop_price is None:
            return False
        self._stop(self._priced_out())
        return True

    def _priced_out(self) -> str:
        return (f"loss cap: {self.good} costs more to buy and carry than {self.market} pays, by over "
                f"{self.max_loss_per_unit} a unit (buy limit {self.stop_price}); no more is bought")

    def _stop(self, reason: str) -> None:
        if not self.stop_requested:  # the first reason stands
            self.stop_requested, self.reason = True, reason

    def _sync(self, ctx: StepContext) -> None:
        """The live params (`PATCH /operations/{id}` changes the plan's) are read again every round."""
        plan = _plan(ctx, self)
        for name in LIVE:
            if plan is not None and hasattr(plan, name):
                setattr(self, name, getattr(plan, name))


def _plan(ctx: StepContext, s: SupplyHaulState):
    """The plan that called the haul (it holds the same contract lease): the one that PATCH changes."""
    if ctx.supervisor is None:
        return None
    holders = (ctx.supervisor.get(h) for h in ctx.supervisor.leases.holders(contract_lease(s.contract_id)))
    return next((h for h in holders if h is not None and h.actor_id != s.actor_id and hasattr(h, LIVE[0])), None)


def _root(ctx: StepContext, s: SupplyHaulState) -> str | None:
    """The top-level actor the haul's ledger entries count for: the one its first ship's lease belongs to."""
    holder = ledger_holder(ctx, s.suppliers[0].ships()[0]) if s.suppliers else None
    return None if holder is None else holder[0]
