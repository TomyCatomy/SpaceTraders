"""The SellCargo actor and its steps."""
from datetime import timedelta

from actors.fetch import FetchMarketState, FetchShipState, known_ship
from actors.sell.plan import SellCargoState, SellPhase, _next, _plan, left, sellable
from actors.sell.planning import plan_route
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.fleet.ship import ShipCargo
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_response

# Before this sale's first transaction, a market read this young is taken (a haul reads it on arrival, seconds before).
MARKET_MAX_AGE = timedelta(seconds=30)


async def fetch_ship(s: SellCargoState, ctx: StepContext) -> Outcome:
    return Call(known_ship(s.ship, s.fresh_ship), then=SellPhase.SAW_SHIP)


async def saw_ship(s: SellCargoState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchShipState)
    ship = fetched.result
    if fetched.from_cache and _doubted(s, ship.cargo):
        s.fresh_ship = True
        return SellPhase.SHIP
    s.fresh_ship = False
    nav = ship.nav
    s.system, s.location, s.nav_status = nav.systemSymbol, nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    s.cargo = {item.symbol: item.units for item in ship.cargo.inventory}
    s.speed, s.capacity = ship.engine.speed, ship.cargo.capacity
    if not s.planned:
        (plan_route if s.route else _plan)(s, ctx)
    return _next(s)


def _doubted(s: SellCargoState, hold: ShipCargo) -> bool:
    """The cached hold shows less than there is to sell: look at the server before giving anything up."""
    cargo = {item.symbol: item.units for item in hold.inventory}
    if s.planned:
        return any(not cargo.get(good) for good in s.plan if not s.sold.get(good))
    return not sellable(s.model_copy(update={"cargo": cargo, "capacity": hold.capacity}))


async def arrived(s: SellCargoState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    s.market_read = None
    return SellPhase.SHIP  # where it is and what the trip left in the hold, from a fresh read


async def fetch_market(s: SellCargoState, ctx: StepContext) -> Outcome:
    # After a sale of our own the cached read is the old price: only the first transaction may use it.
    max_age = None if s.sold or s.fresh_market else MARKET_MAX_AGE
    return Call(FetchMarketState(system=s.system, waypoint=s.location, max_age=max_age), then=SellPhase.SAW_MARKET)


async def saw_market(s: SellCargoState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState)
    market = fetched.result
    if fetched.from_cache and market.tradeGoods is None:  # read while no ship of ours was there: it has no prices
        return Call(FetchMarketState(system=s.system, waypoint=s.location), then=SellPhase.SAW_MARKET)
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
        """A sale may have been applied unseen: read the ship again (and the market, for its volumes). After any
        failed step the ship is read from the server."""
        if s.sub is None:
            s.fresh_ship = s.fresh_market = True
        if s.sub is None and s.phase in (SellPhase.SELL, SellPhase.JETTISON):
            s.phase, s.market_read = SellPhase.SHIP, None

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)
