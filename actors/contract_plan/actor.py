"""The PlanContract actor and the `contract` job."""
from typing import Any

from actors.contract import ContractError, recently_infeasible
from actors.contract_plan.state import CONTRACT_TIME_VALUE, DEFAULT_BORROW, MUTATING, ContractPlanState, PlanPhase
from actors.contract_plan.steps import (
    accept,
    borrow,
    divert,
    fetch_markets,
    fetch_ship,
    fetch_waypoints,
    hauled,
    negotiate,
    negotiate_dock,
    saw_contract,
    saw_contracts,
    saw_markets,
    saw_ship,
    saw_waypoints,
)
from actors.jobs import JOBS, ShipInfo
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, StepContext


class PlanContract(Actor[ContractPlanState]):
    State = ContractPlanState
    steps = {
        PlanPhase.SHIP: fetch_ship,
        PlanPhase.SAW_SHIP: saw_ship,
        PlanPhase.SAW_CONTRACT: saw_contract,
        PlanPhase.SAW_CONTRACTS: saw_contracts,
        PlanPhase.NEGOTIATE_DOCK: negotiate_dock,
        PlanPhase.NEGOTIATE: negotiate,
        PlanPhase.WAYPOINTS: fetch_waypoints,
        PlanPhase.SAW_WAYPOINTS: saw_waypoints,
        PlanPhase.MARKETS: fetch_markets,
        PlanPhase.SAW_MARKETS: saw_markets,
        PlanPhase.BORROW: borrow,
        PlanPhase.DIVERT: divert,
        PlanPhase.ACCEPT: accept,
        PlanPhase.HAULED: hauled,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ContractError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: ContractPlanState, ctx: StepContext) -> None:
        """After a mutating phase the server may have applied the request unseen: start over from SHIP, which
        re-reads the ship and the contract (or the list). A finished sub-actor waiting to be consumed is the truth."""
        if s.sub is not None or s.phase not in MUTATING:
            return
        s.phase = PlanPhase.SHIP


def contract_job(ship: ShipInfo, params: dict[str, Any]) -> ContractPlanState | None:
    """
    Take on a procurement contract with this ship. Params (all optional): `contract_id`, `negotiate` (default true),
    `max_unit_price`, `buyers` (a list of ship symbols), `extraction` (`auto`, the default: running extraction
    operations may carry part of the goods, sourcing.py; `never`: buy only), `borrow` (default DEFAULT_BORROW: at
    most this many pool ships to borrow as buyers when the goods to buy need more holds), `burn` (default true: the
    contract's trips may fly BURN hops), `credit_floor` (default 0: none; the startup script passes its trade
    reserve: buyers never spend below it unless the purchase completes the contract, they wait for credits
    instead), `time_value` (credits/s the trips' routes value the ships' time at, default CONTRACT_TIME_VALUE;
    null: the fastest route). Declines ships without a hold, ships listed as buyers, and,
    for INFEASIBLE_COOLDOWN after a contract failed as infeasible (not sold here, too expensive, no supplier left,
    ...), every ship: the agent holds one contract at a time, so another ship would only fail on the same one. Other
    failures are left to the dispatcher's backoff.
    """
    buyers = list(params.get("buyers") or [])
    if ship.cargo_capacity <= 0 or ship.symbol in buyers:
        return None
    contract_id = params.get("contract_id")
    if recently_infeasible(contract_id) is not None:
        return None
    return ContractPlanState(ship=ship.symbol, contract_id=contract_id, negotiate=params.get("negotiate", True),
                             max_unit_price=params.get("max_unit_price"), buyers=buyers,
                             extraction=str(params.get("extraction", "auto")),
                             borrow=int(params.get("borrow", DEFAULT_BORROW)),
                             credit_floor=int(params.get("credit_floor", 0)), **_travel(params))


def _travel(params: dict[str, Any]) -> dict[str, Any]:
    """The plan's travel settings from job params: `burn` (default true) and `time_value` (CONTRACT_TIME_VALUE)."""
    value = params.get("time_value", CONTRACT_TIME_VALUE)
    return dict(burn=bool(params.get("burn", True)), time_value=None if value is None else float(value))


JOBS.register("contract", contract_job,
              "pick or negotiate a PROCUREMENT contract, find where its goods are sold, accept it and supply it by "
              "buying and by diverting running extraction operations (params: contract_id, negotiate, "
              "max_unit_price, buyers, extraction, borrow, burn, time_value, credit_floor)")
