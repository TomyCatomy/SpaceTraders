"""A trade round's two flights: their fuel and seconds in each flight mode the planner may price them in."""
import itertools
from typing import Iterator, Mapping

from actors.routing import distance, fuel_cost, travel_seconds

Leg = tuple[str, int, int]  # (flight mode, tank units burned, seconds)


def _leg(coords: Mapping[str, tuple[int, int]], a: str, b: str, speed: int, fuel_capacity: int,
         mode: str = "CRUISE") -> tuple[int, int]:
    """(fuel, seconds) of a direct flight in `mode`; 0 if a == b or `a` is unknown (the ship's start, see
    plan_trades)."""
    if a == b or a not in coords:
        return 0, 0
    d = distance(coords[a], coords[b])
    return fuel_cost(d, mode, fuel_capacity), travel_seconds(d, speed, mode)


def _leg_options(coords: Mapping[str, tuple[int, int]], a: str, b: str, speed: int, fuel_capacity: int,
                 burn: bool) -> list[Leg]:
    """The flight a -> b in CRUISE and, with `burn`, in BURN where a BURN hop fits the tank (refuel stops are not
    priced, as for CRUISE) and there is a flight at all (a tankless ship cruises, as TravelTo plans it)."""
    options = [("CRUISE", *_leg(coords, a, b, speed, fuel_capacity))]
    if burn and fuel_capacity > 0 and a != b and a in coords:
        fuel, seconds = _leg(coords, a, b, speed, fuel_capacity, "BURN")
        if fuel <= fuel_capacity:
            options.append(("BURN", fuel, seconds))
    return options


def round_options(coords: Mapping[str, tuple[int, int]], start: str, buy: str, sell: str, speed: int,
                  fuel_capacity: int, burn: bool) -> Iterator[tuple[Leg, Leg]]:
    """Every pair of flight options (start -> buy, buy -> sell), CRUISE first."""
    first = _leg_options(coords, start, buy, speed, fuel_capacity, burn)
    second = _leg_options(coords, buy, sell, speed, fuel_capacity, burn)
    return itertools.product(first, second)
