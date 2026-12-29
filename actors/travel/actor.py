"""The TravelTo actor: read what the plan needs, plan, then run one NavigateTo per hop."""
from actors.fetch import FetchMarketState, FetchShipState, FetchWaypointsState
from actors.jump import system_of
from actors.routing import distance
from actors.sequence import sequence_done_step, sequence_next
from actors.travel.journey import JourneyState
from actors.travel.look import fetch_ship, usable
from actors.travel.plan import _plan, _price_fuel, _see_ship
from actors.travel.state import STATIC_MAX_AGE, WAYPOINTS_MAX_AGE, NoRouteError, TravelPhase, TravelState
from actors.travel.trading import opted_in, stopped, unloaded
from client.errors import is_permanent_error
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_ship

_TRIP_OPTIONS = ("keep_escape_fuel", "drift_escape", "allow_drift", "allow_burn", "use_cargo_fuel", "time_value",
                 "fuel_price", "trade")  # passed on to both legs of a Journey


async def fetch_waypoints(s: TravelState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchShipState)
    if fetched.from_cache and not usable(s, fetched.result.nav):
        return Call(FetchShipState(ship=s.ship), then=TravelPhase.WAYPOINTS)
    s.written_back = fetched.from_cache
    _see_ship(s, fetched.result)
    s.trade = s.trade or opted_in(ctx, s.ship)
    if not s.dest.startswith(f"{s.system}-"):
        return _journey(s)
    return Call(FetchWaypointsState(system=s.system, max_age=WAYPOINTS_MAX_AGE), then=TravelPhase.PLAN)


def _journey(s: TravelState) -> Outcome:
    if not s.allow_jump:
        raise NoRouteError(f"{s.dest} is not in the ship's system {s.system}; pass allow_jump=True to jump there")
    trip = {name: getattr(s, name) for name in _TRIP_OPTIONS}
    journey = JourneyState(ship=s.ship, dest=s.dest, dock=s.dock, system=s.system, trip=trip, via=s.via)
    return Call(journey, then=TravelPhase.JOURNEYED)


async def journeyed(s: TravelState, ctx: StepContext) -> Outcome:
    journey = finished_sub(s, JourneyState)
    s.system, s.location, s.nav_status = system_of(s.dest), s.dest, "DOCKED" if s.dock else "IN_ORBIT"
    if journey.fuel is not None:
        s.fuel = journey.fuel
    return None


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
    s.written_back = False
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
        TravelPhase.JOURNEYED: journeyed,
        TravelPhase.STOPPED: stopped,
        TravelPhase.UNLOADED: unloaded,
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
        s.written_back = False
        _see_ship(s, ship)
        if s.location not in {s.origin, *(h.waypoint for h in s.hops)}:
            s.replans += 1  # off the planned route (counted for observability; the replan is the same either way)
        s.phase = _plan(s)
