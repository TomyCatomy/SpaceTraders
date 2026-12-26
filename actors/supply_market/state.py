"""SupplyPlanState: the plan of a `supply_market` operation, a ContractPlanState whose "contract" is its own order."""
from typing import Any, ClassVar, Literal

from pydantic import model_validator

from actors.contract_plan import ContractPlanState
from actors.contract_plan.margin import fuel_per_unit
from actors.market_drop import SaleLot
from actors.supply_market.haul import SupplyHaulState
from models.contracts.contract import ContractOrder

SOURCES = {"auto": "auto", "buy": "never", "extract": "only"}  # `source` -> the plan's extraction mode


class SupplyPlanState(ContractPlanState):
    kind: Literal["supply_plan"] = "supply_plan"
    remembers_infeasible: ClassVar[bool] = False
    cross_system: ClassVar[bool] = False  # the market and the buyers are in one system, and so are its extractions

    market: str  # the waypoint to supply
    good: str
    units: int  # the total to sell there
    source: Literal["auto", "buy", "extract"] = "auto"
    max_loss_per_unit: int = 0  # buyers stop above the market's price + this - fuel per unit (loss.py)
    max_total_loss: int | None = None  # the operation stops once its ledger loss passes this
    wind_down: bool = False  # stop: buy no more, sell what is aboard (live)
    negotiate: bool = False
    accepted: bool = True  # there is no contract to accept

    sold: int = 0  # units sold at the market, by the haul and the operations that carried units
    reason: str | None = None  # why it ended before every unit was sold
    lots: list[SaleLot] = []  # the haul's sales, kept when it ends (while it runs: `sale_lots()`)

    @model_validator(mode="after")
    def _own_order(self) -> "SupplyPlanState":
        if self.units <= 0:
            raise ValueError("units must be positive")
        self.extraction = SOURCES[self.source]
        if self.contract_id is None:  # the key its diversions and haul go by
            self.contract_id = f"supply:{self.actor_id}"
        if not self.deliveries:
            self.deliveries = [ContractOrder(tradeSymbol=self.good, destinationSymbol=self.market,
                                             unitsRequired=self.units, unitsFulfilled=self.sold)]
        return self

    def live_counts(self) -> dict[str, int]:
        """The counters as views show them: the running haul's, lot by lot (its finished batches' and what the running
        ones did so far), else the plan's own."""
        haul = next((n for n in self.walk() if isinstance(n, SupplyHaulState)), None)
        if haul is None or haul.finished:
            return {}
        live = {"acquired": 0, "delivered": 0, "earned": 0} | haul.live  # the running batches' lots so far
        done = {"earned": haul.earned, "acquired": haul.acquired, "delivered": haul.delivered}
        counts = {k: v + live[k] for k, v in done.items()}
        return {**counts, "sold": counts["delivered"] + sum(haul.diverted_done.values())}

    def haul_state(self, suppliers: list) -> SupplyHaulState:
        seller = self.sellers.get(self.good)
        fuel = 0.0 if seller is None else fuel_per_unit(self, seller, self.market)
        return SupplyHaulState(contract_id=self.contract_id, suppliers=suppliers, burn=self.burn,
                               time_value=self.time_value, diverted=list(self.diversion.granted), market=self.market,
                               good=self.good, units=self.units - self.sold, max_unit_price=self.max_unit_price,
                               max_loss_per_unit=self.max_loss_per_unit, max_total_loss=self.max_total_loss,
                               wind_down=self.wind_down,
                               fuel_per_unit=fuel)

    def clear_hold_keep(self) -> list[str]:
        return [self.good]  # a ship that comes from a trade pool sells its trade goods first

    def budget_tag(self) -> Any:
        """A feed claims the budget: the main one, else it jumps the trading budget's queue (runtime/budget/pool.py)."""
        from runtime.budget import BudgetTag, ClaimKind
        return BudgetTag(kind=ClaimKind.FEED, ref=f"{self.market}:{self.good}", reason=f"feed {self.good}")

    def drop_market(self) -> str:
        return self.market

    def sale_lots(self) -> list[SaleLot]:
        haul = self.sub if isinstance(self.sub, SupplyHaulState) else None
        return haul.lots if haul is not None else self.lots
