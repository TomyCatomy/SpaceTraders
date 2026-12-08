"""Planning the trip's hops from the ship's fuel, the waypoints and the known fuel prices."""
from actors.navigate import cargo_fuel
from actors.routing import DEFAULT_FUEL_PRICE, PLANNED_MODES, Hop, Route, distance, escape_fuel, fuel_cost, plan_route
from actors.travel.state import NoRouteError, TravelPhase, TravelState
from runtime.actor import Outcome, StepContext


def _plan(s: TravelState) -> Outcome:
    """Plan from the ship's position, reading (more) markets first if fuel stops or the escape reserve need them."""
    common = dict(coords=s.coords, start=s.location, dest=s.dest, fuel=s.fuel, fuel_capacity=s.fuel_capacity,
                  speed=s.speed, time_value=s.time_value, fuel_price=s.fuel_price)
    if s.dest not in s.coords:
        raise NoRouteError(f"{s.dest} is not a waypoint of {s.system}")
    route = plan_route(**common, ignore_fuel=True, modes=_modes(s))
    if route is None:
        raise NoRouteError(f"{s.location} or {s.dest} is not a waypoint of {s.system}")
    if s.fuel_capacity > 0 and s.location != s.dest:
        route = _within_fuel(s, common, route)
        if not isinstance(route, Route):
            return route  # read (more) markets first
    return _take(s, route)


def _take(s: TravelState, route: Route) -> Outcome:
    # An empty route still runs one hop to the ship's own position, so that it docks if asked.
    s.origin, s.hops, s.cursor = s.location, route.hops or [Hop(waypoint=s.dest)], 0
    s.planned_seconds = route.seconds
    s.arrival_fuel = route.arrival_fuel(s.fuel, s.fuel_capacity)
    return TravelPhase.HOP


def _within_fuel(s: TravelState, common: dict, route: Route) -> Route | TravelPhase:
    """`route` (planned ignoring fuel) if the tank covers it and keeps the reserve, else the plan with fuel stops,
    or MARKET while markets that may settle it are unread."""
    fits = route.fuel <= s.fuel
    if fits and s.keep_escape_fuel:
        fits = _keeps_reserve(s, s.fuel - route.fuel)
        if fits is None:
            return TravelPhase.MARKET  # the next market may settle it
    if fits:
        return route
    return _plan_with_fuel(s, common) if s.markets_read else TravelPhase.MARKET


def _keeps_reserve(s: TravelState, arrival: int) -> bool | None:
    """
    Whether arriving with `arrival` fuel keeps the escape reserve, from the markets read so far; None if a market not
    read yet (the destination's own, or one within `arrival`) could change the answer.
    """
    if s.markets_read:
        return arrival >= escape_fuel(s.coords, s.dest, s.fuel_stations, s.fuel_capacity)
    unread = s.marketplaces[s.market_cursor:]
    if s.dest in s.fuel_stations or any(_cruise_fuel(s, w) <= arrival for w in s.fuel_stations):
        return True
    if s.dest in unread or any(_cruise_fuel(s, w) <= arrival for w in unread):
        return None
    return False


def _cruise_fuel(s: TravelState, waypoint: str) -> int:
    return fuel_cost(distance(s.coords[s.dest], s.coords[waypoint]))


def _plan_with_fuel(s: TravelState, common: dict) -> Route:
    """The full plan, knowing every fuel station: fuel stops, the escape reserve and, if allowed, BURN and DRIFT."""
    reserve = _escape_reserve(s)
    modes = _modes(s)
    cargo = dict(cargo_fuel=s.cargo_fuel, cargo_room=s.cargo_room) if s.use_cargo_fuel else {}
    route = plan_route(**common, fuel_stations=s.fuel_stations, arrival_fuel=reserve, modes=modes, **cargo)
    if route is None:
        kept = f", keeping {reserve} fuel to leave it again" if reserve else ""
        raise NoRouteError(f"{s.dest} is out of reach from {s.location} with {s.fuel}/{s.fuel_capacity} fuel "
                           f"in {' or '.join(modes)}{kept}; fuel is sold at {s.fuel_stations}")
    return route


def _modes(s: TravelState) -> tuple[str, ...]:
    """The flight modes the trip may plan with: CRUISE, BURN if `allow_burn`, DRIFT if `allow_drift`."""
    allowed = {"CRUISE", "BURN" if s.allow_burn else "CRUISE", "DRIFT" if s.allow_drift else "CRUISE"}
    return tuple(m for m in PLANNED_MODES if m in allowed)


def _escape_reserve(s: TravelState) -> int:
    """Fuel to keep on arrival to reach a fuel station again in CRUISE (0 unless `keep_escape_fuel`)."""
    reserve = escape_fuel(s.coords, s.dest, s.fuel_stations, s.fuel_capacity) if s.keep_escape_fuel else 0
    if reserve > s.fuel_capacity:
        raise NoRouteError(f"{s.dest} is {reserve} fuel from the nearest fuel station, more than the tank "
                           f"({s.fuel_capacity}): the ship could not leave it in CRUISE. Pass keep_escape_fuel=False "
                           f"to go anyway")
    return reserve


def _see_ship(s: TravelState, ship) -> None:
    """Take the ship's position and fuel from a fresh read. In transit, plan from where it is going; the next hop
    waits for the arrival."""
    nav = ship.nav
    s.system, s.nav_status, s.location, s.arrival = nav.systemSymbol, nav.status, nav.waypointSymbol, None
    s.fuel, s.fuel_capacity, s.speed = ship.fuel.current, ship.fuel.capacity, ship.engine.speed
    s.flight_mode = nav.flightMode
    s.cargo_room, s.cargo_fuel = ship.cargo.capacity - ship.cargo.units, cargo_fuel(ship.cargo)
    if nav.status == "IN_TRANSIT":
        s.nav_status, s.location, s.arrival = "IN_ORBIT", nav.route.destination.symbol, nav.route.arrival


def _price_fuel(s: TravelState, ctx: StepContext) -> None:
    """With a time value and no fuel price given: the cheapest FUEL price the cache knows in the system (any age;
    fuel prices move little), else DEFAULT_FUEL_PRICE. Kept on the state, so replans price fuel the same way."""
    if s.time_value is None or s.fuel_price is not None:
        return
    reader = getattr(ctx.cache, "reader", None)
    known = reader.cheapest("FUEL", system=s.system) if hasattr(reader, "cheapest") else []
    s.fuel_price = next((p.purchase_price for p in known if p.listing != "IMPORT"), DEFAULT_FUEL_PRICE)
