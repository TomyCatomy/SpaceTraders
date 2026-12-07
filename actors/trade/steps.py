"""TradeRoute's steps: one API call or sub-actor each."""
import math
from fractions import Fraction

from actors.fetch import FetchAgentState, FetchMarketState, FetchShipState, FetchWaypointsState
from actors.trade.plan import plan_trades, trade_units
from actors.trade.quotes import BUYABLE, MAX_REPLANS, TradeError
from actors.trade.rounds import (
    _drop_plan,
    _free,
    _known_quotes,
    _learn,
    _next,
    _see_cargo,
    _see_ship,
    _share_of_second_leg,
    _start_selling,
    _stop,
    _units_to_buy,
)
from actors.trade.state import TradePhase, TradeState
from actors.travel import STATIC_MAX_AGE, TravelState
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
    return _next(s)


async def plan(s: TradeState, ctx: StepContext) -> Outcome:
    if s.replans > MAX_REPLANS:
        return _stop(s, ctx, f"gave up after {MAX_REPLANS} vanished margins; last: {s.reason}")
    now = ctx.clock.now()
    plans = plan_trades(_known_quotes(s, ctx, now - s.price_max_age), s.coords, s.location, free_cargo=_free(s),
                        credits=s.credits, speed=s.speed, fuel_capacity=s.fuel_capacity,
                        credit_reserve=s.credit_reserve, min_profit=s.min_profit, max_batches=s.max_batches,
                        price_step=s.price_step)
    if not plans:
        return _stop(s, ctx, f"no trade route in {s.system} clears {s.min_profit} credits with prices from the "
                             f"last {s.price_max_age}")
    s.plan, s.selling = plans[0], False
    s.target_units = s.cargo.get(s.plan.good, 0) + s.plan.units
    return _next(s)


async def arrived(s: TradeState, ctx: StepContext) -> Outcome:
    trip = finished_sub(s, TravelState)
    s.location, s.nav_status = trip.dest, "DOCKED"
    if trip.fuel is not None:
        s.fuel = trip.fuel
    return _next(s)


async def fetch_market(s: TradeState, ctx: StepContext) -> Outcome:
    # Fresh: the prices here, now that the ship is here.
    return Call(FetchMarketState(system=s.system, waypoint=s.location), then=TradePhase.SAW_MARKET)


async def saw_market(s: TradeState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState)
    market, plan = fetched.result, s.plan
    _learn(s, market, fetched.fetched_at)
    trade = next((g for g in market.tradeGoods or [] if g.symbol == plan.good), None)
    held = s.cargo.get(plan.good, 0)
    if s.selling:
        if trade is None:
            raise TradeError(f"{plan.good} is not traded at {s.location}; {held} units stay aboard {s.ship}")
        s.price, s.trade_volume = trade.sellPrice, trade.tradeVolume
        return _next(s)
    if trade is None or trade.type not in BUYABLE:
        if held:
            _start_selling(s)
        else:
            _drop_plan(s, f"{plan.good} is not for sale at {s.location}")
        return _next(s)
    if not held:  # re-check the whole round with the fresh price; the trip here is sunk
        units, cost, revenue = trade_units(trade.purchasePrice, trade.tradeVolume, plan.sell_price, plan.sell_volume,
                                           s.target_units, math.inf, s.max_batches, s.price_step)
        fuel_cost = math.ceil(plan.fuel_cost * _share_of_second_leg(s, plan))
        if revenue - cost - fuel_cost < s.min_profit:
            _drop_plan(s, f"margin gone: {plan.good} costs {trade.purchasePrice} at {s.location} "
                          f"(planned {plan.buy_price}), sells for about {plan.sell_price} at {plan.sell_market}")
            return _next(s)
    s.price, s.trade_volume = trade.purchasePrice, trade.tradeVolume
    return _next(s)


async def buy(s: TradeState, ctx: StepContext) -> Outcome:
    good = s.plan.good
    result = await ctx.api.fleet.purchase(s.ship, good, _units_to_buy(s))
    note_response(ctx, s.ship, result)
    _see_cargo(s, result.cargo)
    s.credits = result.agent.credits
    s.bought += result.transaction.units
    s.spent += result.transaction.totalPrice
    s.profit = s.earned - s.spent
    # The next transaction's price is unknown until read: assume it moved by price_step.
    s.price = math.ceil(result.transaction.pricePerUnit * (1 + Fraction(str(s.price_step))))
    return _next(s)


async def sell(s: TradeState, ctx: StepContext) -> Outcome:
    good = s.plan.good
    units = min(s.trade_volume, s.cargo.get(good, 0))
    result = await ctx.api.fleet.sell(s.ship, good, units)
    note_response(ctx, s.ship, result)
    _see_cargo(s, result.cargo)
    s.credits = result.agent.credits
    s.sold += result.transaction.units
    s.earned += result.transaction.totalPrice
    s.profit = s.earned - s.spent
    s.price = result.transaction.pricePerUnit
    return _next(s)
