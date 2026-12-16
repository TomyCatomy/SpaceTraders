"""What FulfillContract leaves to its state: where the goods go, how it learns what is still needed, what a batch's
drop-off is. The defaults are the contract's (read it, deliver to it); `SupplyHaulState` (actors/supply_market)
overrides them to sell at a market. Imports are local: the modules they use need ContractState."""
from typing import Any, ClassVar

from runtime.actor import Outcome, StepContext


class ContractHooks:
    """Mixed into ContractState."""
    remembers_infeasible: ClassVar[bool] = True  # a ContractError is remembered for the `contract` job (state.py)

    def read_target(self) -> Outcome:
        """Start a planning round's read of what is still needed."""
        from actors.contract.state import ContractPhase
        from actors.fetch import FetchContractState
        from runtime.actor import Call
        return Call(FetchContractState(contract_id=self.contract_id), then=ContractPhase.SAW_CONTRACT)

    def see_target(self, ctx: StepContext) -> None:
        """Take over what the read showed: `fulfilled` and `remaining` (good -> units still to deliver)."""
        from actors.contract.progress import _see_contract
        from actors.fetch import FetchContractState
        from runtime.state import finished_sub
        _see_contract(self, finished_sub(self, FetchContractState).result)

    def dropoff_for(self, good: str) -> Any:
        """A batch's drop-off for `good` (a template; the supplier sets its ship)."""
        from actors.deliver import DeliverContractState
        return DeliverContractState(contract_id=self.contract_id, good=good, burn=self.burn, time_value=self.time_value)

    def batch_done(self, batch: Any, info: Any) -> None:
        """A batch finished (counts are taken already)."""

    def note_diverted(self, op_id: str, live: Any) -> None:
        """An operation carrying units for the haul was read (`live`: its state)."""

    def blocked(self) -> bool:
        """Nothing runs and units wait on a price limit: True if the haul gave up on its own (it is then stopping)."""
        return False
