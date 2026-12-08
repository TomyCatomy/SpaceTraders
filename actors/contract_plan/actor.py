"""The PlanContract actor and the `contract` and `mine_contract` jobs."""
from typing import Any, Callable

from actors.contract import ContractError, recently_infeasible
from actors.contract_plan.state import CONTRACT_TIME_VALUE, DEFAULT_BORROW, MUTATING, ContractPlanState, PlanPhase
from actors.contract_plan.steps import (
    accept,
    borrow,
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
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.mining import can_mine
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, StepContext
from runtime.leases import contract_lease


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
    `max_unit_price`, `buyers`, `miners` and `haulers` (lists of ship symbols), `prefer_mining`, `borrow` (default
    DEFAULT_BORROW: at most this many pool ships to borrow as buyers when the goods need more holds), `burn` (default
    true: the contract's trips may fly BURN hops), `time_value` (credits/s the trips' routes value the ships' time
    at, default CONTRACT_TIME_VALUE; null: the fastest route). Declines ships
    without a hold, ships listed as buyers or miners, and, for INFEASIBLE_COOLDOWN after a contract failed as
    infeasible (not sold here, too expensive, no supplier left, ...), every ship: the agent holds one contract at a
    time, so another ship would only fail on the same one. Other failures are left to the dispatcher's backoff.
    """
    buyers, miners = list(params.get("buyers") or []), list(params.get("miners") or [])
    haulers = list(params.get("haulers") or [])
    if ship.cargo_capacity <= 0 or ship.symbol in buyers or ship.symbol in miners:
        return None
    contract_id = params.get("contract_id")
    if recently_infeasible(contract_id) is not None:
        return None
    return ContractPlanState(ship=ship.symbol, contract_id=contract_id, negotiate=params.get("negotiate", True),
                             max_unit_price=params.get("max_unit_price"), buyers=buyers, miners=miners,
                             haulers=haulers, prefer_mining=bool(params.get("prefer_mining", False)),
                             borrow=int(params.get("borrow", DEFAULT_BORROW)), **_travel(params))


def _travel(params: dict[str, Any]) -> dict[str, Any]:
    """The plan's travel settings from job params: `burn` (default true) and `time_value` (CONTRACT_TIME_VALUE)."""
    value = params.get("time_value", CONTRACT_TIME_VALUE)
    return dict(burn=bool(params.get("burn", True)), time_value=None if value is None else float(value))


JOBS.register("contract", contract_job,
              "pick or negotiate a PROCUREMENT contract, find where its goods are sold (or mined), accept it and "
              "supply it (params: contract_id, negotiate, max_unit_price, buyers, miners, haulers, prefer_mining, "
              "borrow, burn, time_value)")


def is_miner(ship: ShipInfo) -> bool:
    return ship.cargo_capacity > 0 and can_mine(ship.mounts)


def is_hauler(ship: ShipInfo) -> bool:
    return ship.cargo_capacity > 0 and not can_mine(ship.mounts) and ship.fuel_capacity > 0


def mine_contract_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> ContractPlanState | None:
    """
    Mine a contract's goods with `miners` (default 1) mining ships and `haulers` (default 1) haulers of this ship's
    system, once that many are idle (`JobContext.idle_ships`, by symbol): a `contract` plan with `prefer_mining`, no
    negotiating, its ship the first hauler (else the first miner, which then also buys what cannot be mined), `burn`
    and `time_value` as for `contract`. The
    offered ship must be one of those chosen. Declines while another contract plan runs (one contract at a time),
    while any actor holds the contract's lease, and after an infeasible failure (INFEASIBLE_COOLDOWN).
    """
    contract_id = params.get("contract_id")
    if not (is_miner(ship) or is_hauler(ship)) or _contract_busy(contract_id, context):
        return None
    pool = [other for other in context.idle_ships.values() if other.system == ship.system]
    miners = _crew(pool, is_miner, int(params.get("miners", 1)))
    haulers = _crew(pool, is_hauler, int(params.get("haulers", 1)))
    if miners is None or haulers is None or ship.symbol not in miners + haulers:
        return None
    return ContractPlanState(ship=(haulers or miners)[0], contract_id=contract_id, negotiate=False, miners=miners,
                             haulers=haulers, prefer_mining=True, **_travel(params))


def _contract_busy(contract_id: str | None, context: JobContext) -> bool:
    """Another contract plan runs (one contract at a time), the contract is leased, or it was lately infeasible."""
    if any(state.kind in ("contract_plan", "contract") and not state.finished for state in context.running()):
        return True
    if contract_id is not None and context.leases.get(contract_lease(contract_id)):
        return True
    return recently_infeasible(contract_id) is not None


def _crew(pool: list[ShipInfo], fits: Callable[[ShipInfo], bool], wanted: int) -> list[str] | None:
    """The first `wanted` ships of `pool` (by symbol) that fit, or None when fewer fit."""
    chosen = sorted(other.symbol for other in pool if fits(other))[:wanted]
    return chosen if len(chosen) == wanted else None


JOBS.register("mine_contract", mine_contract_job,
              "mine a PROCUREMENT contract's goods with idle miners and haulers once enough are idle (params: miners, "
              "haulers, contract_id, burn, time_value)", wants_context=True)
