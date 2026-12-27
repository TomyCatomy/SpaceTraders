"""ScrapShip's steps up to the shipyard: read the ship, empty the hold, travel there."""
from datetime import timedelta

from actors.fetch import FetchShipState, FetchWaypointsState
from actors.scrap.search import search_from
from actors.scrap.state import ScrapPhase, ScrapShipState
from actors.scrap.yards import nearest, yards_in
from actors.sell import SellCargoState
from actors.travel import TravelState
from runtime.actor import Call, Outcome, StepContext
from runtime.state import finished_sub

WAYPOINT_AGE = timedelta(days=1)


async def fetch_ship(s: ScrapShipState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=ScrapPhase.SAW_SHIP)


async def saw_ship(s: ScrapShipState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    s.system, s.location = ship.nav.systemSymbol, ship.nav.route.destination.symbol
    s.holds_goods = any(item.symbol != "FUEL" for item in ship.cargo.inventory)
    return Call(FetchWaypointsState(system=s.system, max_age=WAYPOINT_AGE), then=ScrapPhase.CHOOSE)


async def sold(s: ScrapShipState, ctx: StepContext) -> Outcome:
    finished_sub(s, SellCargoState, allow_failed=True)  # what could not be sold goes with the ship
    return ScrapPhase.SHIP


async def choose(s: ScrapShipState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result  # cached now: the sale's route needs them
    if s.holds_goods and not s.sale_tried:
        s.sale_tried = True
        return Call(SellCargoState(ship=s.ship, route=True, jettison_unsold=True), then=ScrapPhase.SOLD)
    yards = yards_in(ctx, s.system, waypoints)
    if not yards:
        return search_from(s, ctx, waypoints)
    s.waypoint = nearest(waypoints, yards, s.location)
    trip = TravelState(ship=s.ship, dest=s.waypoint, dock=True, keep_escape_fuel=False)  # it goes no further
    return Call(trip, then=ScrapPhase.ARRIVED)


async def arrived(s: ScrapShipState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return ScrapPhase.QUOTE
