"""RouteStop's steps: one API call or sub-actor each."""
from actors.along.decide import deals, due
from actors.along.state import Purchase, RouteStopState, StopPhase
from actors.fetch import FetchAgentState, FetchMarketState
from actors.trade import market_quotes
from actors.travel.lots import Lot
from runtime.actor import Call, Outcome, StepContext
from runtime.budget import ClaimKind
from runtime.state import finished_sub
from runtime.writeback import note_response


async def plan(s: RouteStopState, ctx: StepContext) -> Outcome:
    """Spend requests here only if, by cached prices, something is to be sold or bought."""
    if s.here not in s.markets:
        return None
    if not due(s) and not any(d.start == 0 for d in deals(s, ctx)[1]):
        return None
    return StopPhase.MARKET if s.nav_status == "DOCKED" else StopPhase.DOCK


async def dock(s: RouteStopState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.dock(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status, s.docked_here = result.nav.status, True
    return StopPhase.MARKET


async def fetch_market(s: RouteStopState, ctx: StepContext) -> Outcome:
    return Call(FetchMarketState(system=s.system, waypoint=s.here), then=StopPhase.SAW_MARKET)


async def saw_market(s: RouteStopState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState)
    s.quotes = {q.good: q for q in market_quotes(fetched.result, fetched.fetched_at)}
    s.volumes = {g.symbol: g.tradeVolume for g in fetched.result.tradeGoods or []}
    return StopPhase.NEXT


async def next_trade(s: RouteStopState, ctx: StepContext) -> Outcome:
    s.buying = None
    if _sale(s) is not None:
        return StopPhase.SELL
    stops, found = deals(s, ctx)
    deal = next((d for d in found if d.start == 0 and d.good in s.quotes), None)
    if deal is None:
        return _leave(s)
    s.buying = Purchase(good=deal.good, units=deal.units, sell_at=stops[deal.end], bought_at=s.here,
                        price=-(-deal.cost // deal.units))
    return StopPhase.CREDITS


def _sale(s: RouteStopState) -> Lot | None:
    """The next lot to sell here; a good this market does not trade stays aboard."""
    return next((lot for lot in due(s) if lot.good in s.volumes), None)


def _leave(s: RouteStopState) -> Outcome:
    s.buying = None
    return StopPhase.ORBIT if s.leave_orbit and s.nav_status == "DOCKED" else None


async def sell(s: RouteStopState, ctx: StepContext) -> Outcome:
    lot = _sale(s)
    units = min(lot.units, s.volumes[lot.good])
    result = await ctx.api.fleet.sell(s.ship, lot.good, units)
    note_response(ctx, s.ship, result)
    lot.units -= result.transaction.units
    s.lots = [other for other in s.lots if other.units > 0]
    return StopPhase.NEXT


async def fetch_credits(s: RouteStopState, ctx: StepContext) -> Outcome:
    return Call(FetchAgentState(), then=StopPhase.SAW_CREDITS)


async def saw_credits(s: RouteStopState, ctx: StepContext) -> Outcome:
    credits = finished_sub(s, FetchAgentState).result.credits
    cost = s.buying.units * s.buying.price
    if ctx.budget is None:
        funded = credits >= cost
    else:
        funded = ctx.budget.ask(_key(s), ClaimKind.TRADE, credits, need=cost, want=cost,
                                reason=f"route trade {s.buying.good} {s.here} -> {s.buying.sell_at}").ok
        if not funded:
            ctx.budget.release(_key(s))
    if funded:
        return StopPhase.BUY
    s.unfunded.append(s.buying.good)
    return StopPhase.NEXT


def _key(s: RouteStopState) -> str:
    return f"trade:{s.actor_id}"


async def buy(s: RouteStopState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.purchase(s.ship, s.buying.good, s.buying.units)
    note_response(ctx, s.ship, result)
    took(s, result.transaction.units)
    if ctx.budget is not None:
        ctx.budget.release(_key(s))
    return StopPhase.NEXT


def took(s: RouteStopState, units: int) -> None:
    """`units` of the pending purchase are aboard."""
    good, sell_at = s.buying.good, s.buying.sell_at
    s.bought[good] = s.bought.get(good, 0) + units
    lot = next((x for x in s.lots if x.good == good and x.sell_at == sell_at), None)
    if lot is None:
        s.lots = [*s.lots, Lot(good=good, units=units, sell_at=sell_at, bought_at=s.here)]
    else:
        lot.units += units
    s.buying = None


async def orbit(s: RouteStopState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.orbit(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status = result.nav.status
    return None
