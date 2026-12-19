"""The one-off trip from a given ship's cached position to a route's buy market (pure over a CacheReader)."""
from dataclasses import dataclass
from typing import Any, Mapping

from actors.jump import JumpLink
from actors.prospect.opportunities.cycle import HOUR, best_leg
from actors.prospect.opportunities.models import TradeProspect
from actors.trade import trade_coords


class UnknownShip(LookupError):
    """The ship is not in the cache."""


class NoShipPosition(ValueError):
    """The ship is cached but its waypoint's coordinates are not (its system's waypoints were never read)."""


@dataclass(frozen=True)
class ShipReach:
    """Where a ship is and what it flies with, from the cache."""
    symbol: str
    waypoint: str
    system: str
    speed: int
    fuel_capacity: int


def ship_reach(reader: Any, symbol: str) -> ShipReach:
    """The cached ship `symbol` (its waypoint is the destination while it flies); UnknownShip / NoShipPosition."""
    cached = reader.ship(symbol)
    if cached is None:
        raise UnknownShip(f"no ship {symbol} in the cache")
    ship = cached.value
    reach = ShipReach(symbol, ship.nav.waypointSymbol, ship.nav.systemSymbol, ship.engine.speed, ship.fuel.capacity)
    if reach.waypoint not in trade_coords(reader, [reach.system], {}):
        raise NoShipPosition(f"ship {symbol} is at {reach.waypoint}, whose coordinates are not cached "
                             f"(read the waypoints of {reach.system} first)")
    return reach


def with_reach(reader: Any, ship: ShipReach, routes: list[TradeProspect], systems: list[str],
               links: list[JumpLink]) -> list[TradeProspect]:
    """`routes` with the reach and the first cycle's rate set, from the ship's position (its own speed and tank)."""
    coords: Mapping[str, tuple[int, int]] = trade_coords(reader, sorted({*systems, ship.system}), {})
    return [_reached(r, ship, coords, links) for r in routes]


def _reached(route: TradeProspect, ship: ShipReach, coords: Mapping[str, tuple[int, int]],
             links: list[JumpLink]) -> TradeProspect:
    plan = route.plan
    leg = best_leg(coords, ship.waypoint, plan.buy_market, ship.speed, ship.fuel_capacity, links, plan.modes[0],
                   plan.fuel_price)
    if leg is None:
        return route
    _, seconds, cost = leg
    rate = round(route.credits_per_trip * HOUR / (seconds + route.cycle_seconds), 1)
    return route.model_copy(update={"reach_seconds": seconds, "reach_cost": cost, "first_cycle_per_hour": rate})
