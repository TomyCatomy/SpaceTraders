"""The SellCargo actor and its steps."""
from actors.fetch import FetchMarketState, FetchShipState
from actors.sell.plan import SellCargoState, SellPhase, _next, _plan, left
from actors.sell.planning import plan_route
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_response


async def fetch_ship(s: SellCargoState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=SellPhase.SAW_SHIP)


async def saw_ship(s: SellCargoState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    nav = ship.nav
    s.system, s.location, s.nav_status = nav.systemSymbol, nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    s.cargo = {item.symbol: item.units for item in ship.cargo.inventory}
    s.speed, s.capacity = ship.engine.speed, ship.cargo.capacity
    if not s.planned:
        (plan_route if s.route else _plan)(s, ctx)
    return _next(s)


async def arrived(s: SellCargoState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    s.market_read = None
    return SellPhase.SHIP  # where it is and what the trip left in the hold, from a fresh read


async def fetch_market(s: SellCargoState, ctx: StepContext) -> Outcome:
    return Call(FetchMarketState(system=s.system, waypoint=s.location), then=SellPhase.SAW_MARKET)


async def saw_market(s: SellCargoState, ctx: StepContext) -> Outcome:
    market = finished_sub(s, FetchMarketState).result
    volumes = {g.symbol: g.tradeVolume for g in market.tradeGoods or []}
    prices = {g.symbol: g.sellPrice for g in market.tradeGoods or []}
    s.trade_volume = {}
    for good in [g for g, at in s.plan.items() if at == s.location]:
        if good in volumes and prices[good] >= s.min_price.get(good, 0):
            s.trade_volume[good] = volumes[good]
        else:  # not traded here after all, or under its least price: keep it
            s.kept[good] = s.kept.get(good, 0) + s.cargo.get(good, 0)
            del s.plan[good]
    s.market_read = s.location
    return _next(s)


async def sell(s: SellCargoState, ctx: StepContext) -> Outcome:
    good = min(g for g, at in s.plan.items() if at == s.location and left(s, g) > 0)
    units = min(left(s, good), s.trade_volume[good])
    result = await ctx.api.fleet.sell(s.ship, good, units)
    note_response(ctx, s.ship, result)
    s.cargo = {item.symbol: item.units for item in result.cargo.inventory}
    s.sold[good] = s.sold.get(good, 0) + result.transaction.units
    s.earned += result.transaction.totalPrice
    if good in s.min_price:
        s.market_read = None  # our sale moved the price: read it before the next one
    return _next(s)


async def jettison(s: SellCargoState, ctx: StepContext) -> Outcome:
    good = next(g for g in s.to_jettison if left(s, g, s.jettisoned) > 0)
    units = left(s, good, s.jettisoned)
    result = await ctx.api.fleet.jettison(s.ship, good, units)
    note_response(ctx, s.ship, result)
    s.cargo = {item.symbol: item.units for item in result.cargo.inventory}
    s.jettisoned[good] = s.jettisoned.get(good, 0) + units
    return _next(s)


class SellCargo(Actor[SellCargoState]):
    State = SellCargoState
    steps = {
        SellPhase.SHIP: fetch_ship,
        SellPhase.SAW_SHIP: saw_ship,
        SellPhase.ARRIVED: arrived,
        SellPhase.MARKET: fetch_market,
        SellPhase.SAW_MARKET: saw_market,
        SellPhase.SELL: sell,
        SellPhase.JETTISON: jettison,
    }
    priority = Priority.INCOME

    @staticmethod
    async def reconcile(s: SellCargoState, ctx: StepContext) -> None:
        """A sale may have been applied unseen: read the ship again (and the market, for its volumes)."""
        if s.sub is None and s.phase in (SellPhase.SELL, SellPhase.JETTISON):
            s.phase, s.market_read = SellPhase.SHIP, None

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)
