"""What PlanContract leaves to its state: the haul it starts, the budget tag of its buyers, where diverted goods go.
The defaults are the contract's; `SupplyPlanState` (actors/supply_market) overrides them to sell at a market."""
from typing import Any, ClassVar


class PlanHooks:
    """Mixed into ContractPlanState."""
    remembers_infeasible: ClassVar[bool] = True  # a ContractError is remembered for the `contract` job
    cross_system: ClassVar[bool] = True  # extraction operations of other systems may carry goods (xsys.py)

    def haul_state(self, suppliers: list) -> Any:
        """The FulfillContract state to `Call` once the sources are known."""
        from actors.contract import ContractState
        return ContractState(contract_id=self.contract_id, suppliers=suppliers, burn=self.burn,
                             time_value=self.time_value, diverted=list(self.diversion.granted))

    def budget_tag(self) -> Any:
        """How the buyers ask the budget: a contract's goods are its first claim (runtime/budget/ranking.py)."""
        from actors.contract_plan.score import contract_score
        from runtime.budget import BudgetTag, ClaimKind
        return BudgetTag(kind=ClaimKind.CONTRACT, ref=self.contract_id or "",
                         score=contract_score(self), reason=f"contract {self.contract_id} goods")

    def drop_market(self) -> str | None:
        """A market the diverted goods are sold at, instead of delivered to the contract."""
        return None

    def clear_hold_keep(self) -> list[str] | None:
        """Goods a supplier ship keeps when it first starts: everything else aboard is sold before it goes to buy (a
        ship that came from another job). None: the hold is left as it is (a contract may need what is aboard)."""
        return None
