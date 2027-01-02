"""The PlanSupply and FulfillSupply actors and the `supply_market` job."""
from typing import Any

from actors.contract import ContractError, FulfillContract
from actors.contract_plan import CONTRACT_TIME_VALUE, PlanContract
from actors.contract_plan.divert import release
from actors.contract_plan.state import DEFAULT_BORROW, PlanPhase
from actors.contract_plan.steps import saw_waypoints as contract_saw_waypoints
from actors.contract_plan.steps import see_ship
from actors.contract_plan.suppliers import _next
from actors.jobs import JOBS, ShipInfo
from actors.supply_market.haul import SupplyHaulState
from actors.supply_market.state import SupplyPlanState
from runtime.actor import Outcome, StepContext
from runtime.cache import system_of
from runtime.state import finished_sub


async def saw_ship(s: SupplyPlanState, ctx: StepContext) -> Outcome:
    see_ship(s)
    if system_of(s.market) != s.system:
        raise ContractError(f"{s.market} is not in the ship's system {s.system}: a supply plan stays in one system")
    return _next(s, ctx)


async def saw_waypoints(s: SupplyPlanState, ctx: StepContext) -> Outcome:
    outcome = await contract_saw_waypoints(s, ctx)
    if s.market not in s.marketplaces:
        raise ContractError(f"{s.market} is not a marketplace")
    return outcome


async def hauled(s: SupplyPlanState, ctx: StepContext) -> Outcome:
    haul = finished_sub(s, SupplyHaulState)  # a failed haul fails the plan
    await release(ctx, s, s.diversion.granted)  # the operations go back to selling (a failed haul: they lapse)
    s.fulfilled, s.reason, s.lots = haul.fulfilled, haul.reason, haul.lots
    s.earned, s.acquired, s.delivered = haul.earned, haul.acquired, haul.delivered
    s.sold = haul.delivered + sum(haul.diverted_done.values())
    return None


class PlanSupply(PlanContract):
    State = SupplyPlanState
    steps = {**PlanContract.steps, PlanPhase.SAW_SHIP: saw_ship, PlanPhase.SAW_WAYPOINTS: saw_waypoints,
             PlanPhase.HAULED: hauled}


class FulfillSupply(FulfillContract):
    State = SupplyHaulState


def supply_market_job(ship: ShipInfo, params: dict[str, Any]) -> SupplyPlanState | None:
    """
    Supply a market with a good, from this ship. Params: `market`, `good`, `units` (required), `source` (`auto`, the
    default: the contract sourcing rule decides between buying and diverting running extraction operations; `buy`;
    `extract`: only diversion), `max_unit_price` (a hard buy limit), `max_loss_per_unit` (default 0) and
    `max_total_loss` (the loss cap, see SupplyPlanState), `buyers`, `borrow` (default DEFAULT_BORROW), `burn`
    (default true) and `time_value` (default CONTRACT_TIME_VALUE; null: the fastest route). Declines ships without a
    hold and ships listed as buyers.
    """
    buyers = list(params.get("buyers") or [])
    if ship.cargo_capacity <= 0 or ship.symbol in buyers:
        return None
    value = params.get("time_value", CONTRACT_TIME_VALUE)
    return SupplyPlanState(ship=ship.symbol, market=params["market"], good=params["good"], units=int(params["units"]),
                           source=params.get("source", "auto"), max_unit_price=params.get("max_unit_price"),
                           max_loss_per_unit=int(params.get("max_loss_per_unit", 0)),
                           max_total_loss=params.get("max_total_loss"), buyers=buyers,
                           borrow=int(params.get("borrow", DEFAULT_BORROW)),
                           route_trade=bool(params.get("route_trade", False)), burn=bool(params.get("burn", True)),
                           time_value=None if value is None else float(value))


JOBS.register("supply_market", supply_market_job,
              "buy a good (or take it from running extraction operations) and sell it at one market, within a loss "
              "cap (params: market, good, units, source, max_unit_price, max_loss_per_unit, max_total_loss, buyers, "
              "borrow, burn, time_value)")
