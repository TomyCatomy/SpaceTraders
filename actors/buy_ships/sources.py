"""Ranking the known shipyards of a type across every known system: the cheapest source, or with `delivery` the
cheapest once the trips are counted (pure over a TripMap)."""
from dataclasses import dataclass

from actors.buy_ships.costs import TripMap
from actors.buy_ships.models import Leg, Target, YardCost
from actors.buy_ships.state import Spot
from actors.jump import system_of
from actors.prospect.opportunities import YardPrice


@dataclass(frozen=True)
class Sourcing:
    """What the ranking needs besides the yards: who could stand at a yard, and where the bought ship goes."""
    trips: TripMap
    candidates: dict[str, Spot]  # ships that may go to a yard as the presence ship
    docked: set[str]  # yards where a ship of ours is docked: no presence ship needs to travel
    speed: int  # the bought type's engine speed
    tank: int | None  # and its fuel capacity
    target: Target | None
    delivery: bool


def rank_yards(yards: list[YardPrice], how: Sourcing) -> list[YardCost]:
    """The yards a presence ship can get to (or where one is docked), best first: by price (with `delivery`: price
    plus the presence ship's trip and the bought ship's trip to the target); yards from which a known target cannot
    be reached come last; ties go to the shorter presence trip, then the name."""
    ranked = [cost for cost in (_cost(y, how) for y in yards) if cost is not None]
    return sorted(ranked, key=lambda c: (how.target is not None and c.delivery_trip is None, c.total,
                                         _trip_cost(c.presence_trip), c.shipyard))


def _cost(yard: YardPrice, how: Sourcing) -> YardCost | None:
    presence, trip = (None, None) if yard.shipyard in how.docked else _presence(yard.shipyard, how)
    if presence is None and yard.shipyard not in how.docked:
        return None
    delivery = None if how.target is None else how.trips.trip(yard.shipyard, how.target, how.speed, how.tank)
    extra = _trip_cost(trip) + _trip_cost(delivery) if how.delivery else 0
    return YardCost(shipyard=yard.shipyard, system=yard.system, price=yard.price, prices_at=yard.prices_at,
                    presence=presence, presence_trip=trip, delivery_trip=delivery, total=yard.price + extra)


def _presence(yard: str, how: Sourcing) -> tuple[str | None, Leg | None]:
    """The candidate whose trip to `yard` costs least (satellites first on a tie), with its trip; (None, None): none
    can get there."""
    dest = Target(system=system_of(yard), waypoint=yard)
    trips = [(trip.cost, spot.role != "SATELLITE", symbol, trip) for symbol, spot in sorted(how.candidates.items())
             if (trip := _trip(how, spot, dest)) is not None]
    if not trips:
        return None, None
    best = min(trips, key=lambda t: t[:3])
    return best[2], best[3]


def _trip(how: Sourcing, spot: Spot, dest: Target) -> Leg | None:
    if spot.waypoint == dest.waypoint:
        return Leg()
    return how.trips.trip(spot.waypoint, dest, spot.speed, spot.fuel_capacity)


def _trip_cost(leg: Leg | None) -> int:
    return 0 if leg is None else leg.cost
