"""TradeRoute's steps: one API call or sub-actor each."""
import httpx

from actors.fetch import (
    FetchAgentState,
    FetchJumpGateState,
    FetchMarketState,
    FetchShipState,
    FetchWaypointsState,
)
from actors.trade.budget import paid, refresh_cash, reserve_round, settle
from actors.trade.history import _end_round, _log_round, _start_round
from actors.trade.quotes import MAX_REPLANS
from actors.trade.reading import _bought, _plans, _purchase_price, _sale_price, _see_destination, _sold
from actors.trade.rounds import (
    _give_up_buying,
    _learn,
    _next,
    _see_ship,
    _stop,
    _units_to_buy,
)
from actors.trade.state import TradePhase, TradeState
from actors.trade.systems import unread_gate
from actors.trade.unload import unload
from actors.travel import STATIC_MAX_AGE, TravelState
from client.errors import INSUFFICIENT_CREDITS, error_code
from runtime.actor import Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_response


async def fetch_ship(s: TradeState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=TradePhase.SAW_SHIP)


async def saw_ship(s: TradeState, ctx: StepContext) -> Outcome:
    _see_ship(s, finished_sub(s, FetchShipState).result)
    if s.coords is None:
        return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=TradePhase.SAW_WAYPOINTS)
    return _next(s)


async def saw_waypoints(s: TradeState, ctx: StepContext) -> Outcome:
    s.coords = {w.symbol: (w.x, w.y) for w in finished_sub(s, FetchWaypointsState).result}
    return _next(s)


async def fetch_credits(s: TradeState, ctx: StepContext) -> Outcome:
    return Call(FetchAgentState(), then=TradePhase.SAW_CREDITS)


async def saw_credits(s: TradeState, ctx: StepContext) -> Outcome:
    s.credits = finished_sub(s, FetchAgentState).result.credits
    refresh_cash(s, ctx)
    return _next(s)


def _read_gate(s: TradeState, ctx: StepContext) -> Outcome | None:
    """With cross_system, the connections of the gate here, once, if the cache never read them."""
    gate = unread_gate(getattr(ctx.cache, "reader", None), s.system) if s.cross_system else None
    if gate is None or gate in s.asked_gates:
        return None
    s.asked_gates.append(gate)
    return Call(FetchJumpGateState(system=s.system, waypoint=gate, max_age=STATIC_MAX_AGE), then=TradePhase.PLAN)


async def plan(s: TradeState, ctx: StepContext) -> Outcome:
    if isinstance(s.sub, FetchJumpGateState):
        finished_sub(s, FetchJumpGateState)
    if (read := _read_gate(s, ctx)) is not None:
        return read
    if s.replans > MAX_REPLANS:
        return _stop(s, ctx, f"gave up after {MAX_REPLANS} vanished margins; last: {s.reason}")
    refresh_cash(s, ctx)
    plans = await _plans(s, ctx)
    cleared = unload(s, ctx, plans[0].good if plans else None)
    if cleared is not None:
        return cleared
    if not plans:
        return _stop(s, ctx, f"no trade route in {s.system} clears {s.min_profit} credits with prices from the "
                             f"last {s.price_max_age}")
    s.plan, s.selling = plans[0], False
    s.target_units = s.cargo.get(s.plan.good, 0) + s.plan.units
    _start_round(s, ctx.clock.now())
    reserve_round(s, ctx)
    return _next(s)


async def arrived(s: TradeState, ctx: StepContext) -> Outcome:
    trip = finished_sub(s, TravelState)
    s.location, s.nav_status, s.system = trip.dest, "DOCKED", trip.system or s.system
    if trip.fuel is not None:
        s.fuel = trip.fuel
    return _next(s)


async def fetch_market(s: TradeState, ctx: StepContext) -> Outcome:
    # Fresh: the prices here, now that the ship is here.
    return Call(FetchMarketState(system=s.system, waypoint=s.location), then=TradePhase.SAW_MARKET)


async def saw_market(s: TradeState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState)
    _learn(s, fetched.result, fetched.fetched_at)
    trade = next((g for g in fetched.result.tradeGoods or [] if g.symbol == s.plan.good), None)
    _see_destination(s, ctx)
    outcome = _sale_price(s, trade) if s.selling else _purchase_price(s, trade)
    settle(s, ctx)
    return outcome


def _refused(s: TradeState, ctx: StepContext) -> Outcome:
    """Others spent the credits since they were read: sell what is aboard, or plan again with fresh credits (at most
    MAX_REPLANS times; a pool runs the ship again later)."""
    s.credits = s.cash = None
    outcome = _give_up_buying(s, f"the credits no longer buy {s.plan.good} at {s.location} (4600)")
    settle(s, ctx)
    return outcome


async def buy(s: TradeState, ctx: StepContext) -> Outcome:
    try:
        result = await ctx.api.fleet.purchase(s.ship, s.plan.good, _units_to_buy(s))
    except httpx.HTTPStatusError as error:
        if error_code(error) != INSUFFICIENT_CREDITS:
            raise
        return _refused(s, ctx)
    note_response(ctx, s.ship, result)
    _bought(s, result)
    paid(s, ctx, result.transaction.totalPrice)
    refresh_cash(s, ctx)
    outcome = _next(s)
    settle(s, ctx)
    return outcome


async def sell(s: TradeState, ctx: StepContext) -> Outcome:
    units = min(s.trade_volume, s.cargo.get(s.plan.good, 0))
    result = await ctx.api.fleet.sell(s.ship, s.plan.good, units)
    note_response(ctx, s.ship, result)
    _sold(s, result)
    if s.cargo.get(s.plan.good, 0) == 0:
        _log_round(s, ctx)
        _end_round(s, ctx.clock.now())
    refresh_cash(s, ctx)
    outcome = _next(s)
    settle(s, ctx)
    return outcome
