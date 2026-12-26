"""PlanContract's steps: one API call or sub-actor each."""
from actors.contract import ContractError, ContractState
from actors.contract_plan.divert import divert_wait, release
from actors.contract_plan.loans import _take_offered
from actors.contract_plan.sources import _see_contract, pick_contract
from actors.contract_plan.state import ContractPlanState, PlanPhase, _remembers_infeasible
from actors.contract_plan.suppliers import _learn_cached_prices, _next, _see_market
from actors.fetch import (
    FetchContractsState,
    FetchContractState,
    FetchMarketState,
    FetchShipState,
    FetchWaypointsState,
)
from actors.travel import STATIC_MAX_AGE
from runtime.actor import Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_contract, note_response


async def fetch_ship(s: ContractPlanState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=PlanPhase.SAW_SHIP)


def see_ship(s: ContractPlanState) -> None:
    """Take over the ship that was just read (position, hold, speed)."""
    ship = finished_sub(s, FetchShipState).result
    nav, s.cargo_capacity, s.speed = ship.nav, ship.cargo.capacity, ship.engine.speed
    s.system, s.location, s.nav_status = nav.systemSymbol, nav.waypointSymbol, nav.status
    s.aboard = {item.symbol: item.units for item in ship.cargo.inventory}
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol


async def saw_ship(s: ContractPlanState, ctx: StepContext) -> Outcome:
    see_ship(s)
    if s.contract_id is not None:
        return Call(FetchContractState(contract_id=s.contract_id), then=PlanPhase.SAW_CONTRACT)
    return Call(FetchContractsState(), then=PlanPhase.SAW_CONTRACTS)


@_remembers_infeasible
async def saw_contract(s: ContractPlanState, ctx: StepContext) -> Outcome:
    _see_contract(s, finished_sub(s, FetchContractState).result)
    return _next(s, ctx)


@_remembers_infeasible
async def saw_contracts(s: ContractPlanState, ctx: StepContext) -> Outcome:
    contract = pick_contract(finished_sub(s, FetchContractsState).result, ctx.clock.now())
    if contract is None:
        if not s.negotiate:
            raise ContractError("no usable contract, and negotiating is off")
        return PlanPhase.NEGOTIATE if s.nav_status == "DOCKED" else PlanPhase.NEGOTIATE_DOCK
    _see_contract(s, contract)
    return _next(s, ctx)


async def negotiate_dock(s: ContractPlanState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.dock(s.ship)
    note_response(ctx, s.ship, result)
    nav = result.nav
    s.nav_status, s.location = nav.status, nav.waypointSymbol
    return PlanPhase.NEGOTIATE


@_remembers_infeasible
async def negotiate(s: ContractPlanState, ctx: StepContext) -> Outcome:
    contract = await ctx.api.contracts.negotiate(s.ship)
    note_contract(ctx, contract)
    s.negotiated = True
    _see_contract(s, contract)
    return _next(s, ctx)


async def fetch_waypoints(s: ContractPlanState, ctx: StepContext) -> Outcome:
    return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=PlanPhase.SAW_WAYPOINTS)


@_remembers_infeasible
async def saw_waypoints(s: ContractPlanState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    s.coords = {w.symbol: (w.x, w.y) for w in waypoints}
    s.marketplaces = sorted(w.symbol for w in waypoints if any(t.symbol == "MARKETPLACE" for t in w.traits or []))
    s.market_cursor = 0
    if s.marketplaces:
        return PlanPhase.MARKETS
    s.markets_read = True
    return _next(s, ctx)


async def fetch_markets(s: ContractPlanState, ctx: StepContext) -> Outcome:
    order = FetchMarketState(system=s.system, waypoint=s.marketplaces[s.market_cursor], max_age=STATIC_MAX_AGE)
    return Call(order, then=PlanPhase.SAW_MARKETS)


@_remembers_infeasible
async def saw_markets(s: ContractPlanState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState)
    _see_market(s, fetched.waypoint, fetched.result, ctx.clock.now() - fetched.fetched_at <= s.price_max_age)
    s.market_cursor += 1
    if s.market_cursor < len(s.marketplaces):
        return PlanPhase.MARKETS
    s.markets_read = True
    _learn_cached_prices(s, ctx)
    return _next(s, ctx)


@_remembers_infeasible
async def accept(s: ContractPlanState, ctx: StepContext) -> Outcome:
    result = await ctx.api.contracts.accept(s.contract_id)
    note_response(ctx, None, result)
    _see_contract(s, result.contract)
    s.earned += s.on_accepted
    return _next(s, ctx)


async def borrow(s: ContractPlanState, ctx: StepContext) -> Outcome:
    """Woken by the lender's nudge or at BORROW_WAIT: go on with whatever was lent."""
    if _take_offered(s, ctx):
        return PlanPhase.BORROW
    return _next(s, ctx)


async def divert(s: ContractPlanState, ctx: StepContext) -> Outcome:
    """Woken by the dispatcher's answer (the operations took their share) or at DIVERT_WAIT."""
    if await divert_wait(s, ctx):
        return PlanPhase.DIVERT
    return _next(s, ctx)


async def hauled(s: ContractPlanState, ctx: StepContext) -> Outcome:
    haul = finished_sub(s, ContractState)  # a failed haul fails the plan
    await release(ctx, s, s.diversion.granted)  # the operations go back to selling (a failed haul: they lapse)
    s.fulfilled = haul.fulfilled
    s.earned += haul.earned
    s.acquired, s.delivered = haul.acquired, haul.delivered
    return None
