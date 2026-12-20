"""What the trip keeps for leaving its destination again: fuel in the tank, FUEL in the hold, or a DRIFT reserve."""
from typing import Iterator

from actors.routing import DRIFT_RESERVE, escape_cargo, escape_fuel, topped_up
from actors.travel.state import NoRouteError, TravelState

CRUISE, CARGO, DRIFT, NONE = "CRUISE", "CARGO_FUEL", "DRIFT", "NONE"  # how the ship can leave (TravelState.escape)


def escapes(s: TravelState) -> Iterator[tuple[str, int, int]]:
    """
    The ways to arrive, best first, as (escape, fuel in the tank, FUEL units in the hold): with the CRUISE reserve in
    the tank where the tank holds it; else, with `use_cargo_fuel` and a hold, topped up with `escape_cargo` units
    kept in the hold to cruise out refuelling from them; then, with `drift_escape`, with DRIFT_RESERVE fuel to drift
    out. Without `keep_escape_fuel`: nothing kept.
    """
    if not s.keep_escape_fuel:
        yield NONE, 0, 0
        return
    reserve = escape_fuel(s.coords, s.dest, s.fuel_stations, s.fuel_capacity)
    if reserve <= s.fuel_capacity:
        yield CRUISE, reserve, 0
    elif s.use_cargo_fuel and s.cargo_fuel + s.cargo_room > 0:
        units = escape_cargo(s.coords, s.dest, s.fuel_stations, s.fuel_capacity, s.speed, s.cargo_fuel + s.cargo_room)
        if units is not None:
            yield CARGO, topped_up(s.fuel_capacity), units
    if s.drift_escape and reserve > DRIFT_RESERVE:
        yield DRIFT, DRIFT_RESERVE, 0


def no_route(s: TravelState, modes: tuple[str, ...]) -> NoRouteError:
    reserve = escape_fuel(s.coords, s.dest, s.fuel_stations, s.fuel_capacity) if s.keep_escape_fuel else 0
    if reserve > s.fuel_capacity:
        hold = "" if s.use_cargo_fuel and s.cargo_fuel + s.cargo_room > 0 else " and no FUEL can be kept in the hold"
        return NoRouteError(
            f"{s.dest} is {reserve} fuel from the nearest fuel station, more than the tank ({s.fuel_capacity}){hold}: "
            f"the ship could not leave it in CRUISE. Pass drift_escape=True to keep fuel to drift out "
            f"(an extraction site: its `drift` setting, e.g. add_ships/move_ships with drift=true), or "
            f"keep_escape_fuel=False to go anyway")
    kept = f", keeping {reserve} fuel to leave it again" if reserve else ""
    return NoRouteError(f"{s.dest} is out of reach from {s.location} with {s.fuel}/{s.fuel_capacity} fuel "
                        f"in {' or '.join(modes)}{kept}; fuel is sold at {s.fuel_stations}")
