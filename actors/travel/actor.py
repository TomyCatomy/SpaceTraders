"""The TravelTo actor: read what the plan needs, plan, then run one NavigateTo per hop."""
from actors.fetch import FetchMarketState, FetchShipState, FetchWaypointsState
from actors.routing import distance
from actors.sequence import sequence_done_step, sequence_next
from actors.travel.plan import _plan, _price_fuel, _see_ship
from actors.travel.state import STATIC_MAX_AGE, NoRouteError, TravelPhase, TravelState
from client.errors import is_permanent_error
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_ship


async def fetch_ship(s: TravelState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=TravelPhase.WAYPOINTS)


async def fetch_waypoints(s: TravelState, ctx: StepContext) -> Outcome:
    _see_ship(s, finished_sub(s, FetchShipState).result)
    if not s.dest.startswith(f"{s.system}-"):
        raise NoRouteError(f"{s.dest} is not in the ship's system {s.system}; TravelTo does not jump or warp")
    return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=TravelPhase.PLAN)


async def read_waypoints(s: TravelState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    s.coords = {w.symbol: (w.x, w.y) for w in waypoints}
    markets = [w.symbol for w in waypoints if any(t.symbol == "MARKETPLACE" for t in w.traits or [])]
    here = s.coords.get(s.dest)
    s.marketplaces = sorted(markets, key=lambda w: (0.0 if here is None else distance(here, s.coords[w]), w))
    s.markets_read = not s.marketplaces
    _price_fuel(s, ctx)
    return _plan(s)


async def fetch_market(s: TravelState, ctx: StepContext) -> Outcome:
    order = FetchMarketState(system=s.system, waypoint=s.marketplaces[s.market_cursor], max_age=STATIC_MAX_AGE)
    return Call(order, then=TravelPhase.MARKET_READ)


async def read_market(s: TravelState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState)
    market = fetched.result
    if any(item.symbol == "FUEL" for item in [*market.exports, *market.exchange]):  # imports are not for sale
        s.fuel_stations.append(fetched.waypoint)
    s.market_cursor += 1
    s.markets_read = s.market_cursor >= len(s.marketplaces)
    return _plan(s)


async def replan(s: TravelState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=TravelPhase.REPLANNED)


async def replanned(s: TravelState, ctx: StepContext) -> Outcome:
    _see_ship(s, finished_sub(s, FetchShipState).result)
    s.replans += 1
    return _plan(s)


class TravelTo(Actor[TravelState]):
    State = TravelState
    steps = {
        TravelPhase.SHIP: fetch_ship,
        TravelPhase.WAYPOINTS: fetch_waypoints,
        TravelPhase.PLAN: read_waypoints,
        TravelPhase.MARKET: fetch_market,
        TravelPhase.MARKET_READ: read_market,
        TravelPhase.HOP: sequence_next,
        TravelPhase.NEXT: sequence_done_step,
        TravelPhase.REPLAN: replan,
        TravelPhase.REPLANNED: replanned,
    }

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, NoRouteError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: TravelState, ctx: StepContext) -> None:
        """
        Before a route exists the steps only read, and nothing but this actor moves the ship (it holds the lease), so
        there is nothing to fix. A finished sub-actor (hop or fetch) waiting to be consumed is the truth already.
        Otherwise (between hops) re-read the ship and replan from where it really is. This is a direct GET: reconcile
        cannot `Call` a fetch actor.
        """
        if s.hops is None or s.sub is not None:
            return
        ship = await ctx.api.fleet.get_ship(s.ship)
        note_ship(ctx, ship)
        _see_ship(s, ship)
        if s.location not in {s.origin, *(h.waypoint for h in s.hops)}:
            s.replans += 1  # off the planned route (counted for observability; the replan is the same either way)
        s.phase = _plan(s)
