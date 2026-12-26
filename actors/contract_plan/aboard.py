"""Contract goods the hauler already carries (from a run that failed before delivering) are delivered first."""
from actors.contract_plan.sources import _open_goods
from actors.contract_plan.state import ContractPlanState, PlanPhase
from actors.deliver import DeliverContractState
from runtime.actor import Call, Outcome


def deliver_aboard(s: ContractPlanState) -> Outcome | None:
    """A delivery of the first open good aboard, then the plan reads the ship and contract again; None: none."""
    good = next((t.tradeSymbol for t in _open_goods(s) if s.aboard.get(t.tradeSymbol, 0) > 0), None)
    if good is None:
        return None
    return Call(DeliverContractState(ship=s.ship, contract_id=s.contract_id, good=good, burn=s.burn,
                                     time_value=s.time_value), then=PlanPhase.SHIP)
