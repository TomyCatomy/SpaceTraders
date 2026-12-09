"""A trade round's two flights: their fuel, seconds and jump credits in each flight mode the planner may price."""
import itertools
from typing import Iterator, Mapping, Sequence

from actors.jump import JumpLink, link_between, system_of
from actors.routing import distance, fuel_cost, travel_seconds

Leg = tuple[str, int, int, int]  # (flight mode, tank units burned, seconds, credits paid for jumps)


Links = Sequence[JumpLink] | None  # None: one system, no jumps (the default; system symbols are not looked at)


def _leg(coords: Mapping[str, tuple[int, int]], a: str, b: str, speed: int, fuel_capacity: int,
         mode: str = "CRUISE", links: Links = None) -> tuple[int, int, int] | None:
    """(fuel, seconds, jump credits) of a direct flight in `mode`; 0s if a == b or `a` is unknown (the ship's start,
    see plan_trades). With `links`, a and b in different systems: the flight to the link's gate, the jump (its
    ANTIMATTER, its cooldown counted as time) and the flight on from the far gate; None without a direct link."""
    if a == b or a not in coords:
        return 0, 0, 0
    if links is not None and system_of(a) != system_of(b):
        return _jump_leg(coords, a, b, speed, fuel_capacity, mode, links)
    d = distance(coords[a], coords[b])
    return fuel_cost(d, mode, fuel_capacity), travel_seconds(d, speed, mode), 0


def _jump_leg(coords: Mapping[str, tuple[int, int]], a: str, b: str, speed: int, fuel_capacity: int, mode: str,
              links: Sequence[JumpLink]) -> tuple[int, int, int] | None:
    link = link_between(links, system_of(a), system_of(b))
    if link is None or link.origin not in coords or link.dest not in coords:
        return None
    to_gate = _leg(coords, a, link.origin, speed, fuel_capacity, mode)
    on = _leg(coords, link.dest, b, speed, fuel_capacity, mode)
    return to_gate[0] + on[0], to_gate[1] + on[1] + link.cooldown, link.antimatter


def _leg_options(coords: Mapping[str, tuple[int, int]], a: str, b: str, speed: int, fuel_capacity: int,
                 burn: bool, links: Links = None) -> list[Leg]:
    """The flight a -> b in CRUISE and, with `burn`, in BURN where a BURN hop fits the tank (refuel stops are not
    priced, as for CRUISE) and there is a flight at all (a tankless ship cruises, as TravelTo plans it). [] where
    no link joins the two systems."""
    cruise = _leg(coords, a, b, speed, fuel_capacity, "CRUISE", links)
    if cruise is None:
        return []
    options = [("CRUISE", *cruise)]
    if burn and fuel_capacity > 0 and a != b and a in coords:
        fuel, seconds, credits = _leg(coords, a, b, speed, fuel_capacity, "BURN", links)
        if fuel <= fuel_capacity:
            options.append(("BURN", fuel, seconds, credits))
    return options


def round_options(coords: Mapping[str, tuple[int, int]], start: str, buy: str, sell: str, speed: int,
                  fuel_capacity: int, burn: bool, links: Links = None) -> Iterator[tuple[Leg, Leg]]:
    """Every pair of flight options (start -> buy, buy -> sell), CRUISE first."""
    first = _leg_options(coords, start, buy, speed, fuel_capacity, burn, links)
    second = _leg_options(coords, buy, sell, speed, fuel_capacity, burn, links)
    return itertools.product(first, second)
