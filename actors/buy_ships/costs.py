"""What a trip between two waypoints (maybe systems apart) costs, estimated from the cache alone (pure)."""
from typing import Any

from actors.buy_ships.models import Leg, Target
from actors.jump import JumpLink, jump_path, system_of
from actors.routing import DEFAULT_FUEL_PRICE, FUEL_UNIT, distance, fuel_cost, travel_seconds


class TripMap:
    """The cache's waypoints (coordinates), jump links and FUEL price, for `trip`: straight CRUISE flights within each
    system (no refuel stops), one jump per link of the fewest-jump path (`jump_path`), each with its cooldown."""

    def __init__(self, reader: Any, links: list[JumpLink], max_jumps: int, time_value: float,
                 coords: dict[str, tuple[int, int]] | None = None) -> None:
        self.reader, self.links, self.max_jumps, self.time_value = reader, links, max_jumps, time_value
        self.coords = dict(coords or {})
        self._systems: set[str] = set()
        self._paths: dict[tuple[str, str], list[JumpLink] | None] = {}
        self.fuel_price = _fuel_price(reader)

    def trip(self, start: str, dest: Target, speed: int, tank: int | None) -> Leg | None:
        """From waypoint `start` to `dest` (its system's gate when it names no waypoint); None: no known path."""
        path = self._path(system_of(start), dest.system)
        if path is None:
            return None
        stops = [start, *(gate for link in path for gate in (link.origin, link.dest)),
                 dest.waypoint or (path[-1].dest if path else start)]
        flights = [self._distance(a, b) for a, b in zip(stops[::2], stops[1::2])]
        seconds = sum(travel_seconds(d, max(1, speed)) for d in flights if d > 0) + sum(j.cooldown for j in path)
        fuel = sum(fuel_cost(d, "CRUISE", tank) for d in flights if d > 0) * self.fuel_price / FUEL_UNIT
        return Leg(jumps=len(path), via=[link.dest for link in path], antimatter=sum(j.antimatter for j in path),
                   fuel=round(fuel), seconds=seconds, time_credits=round(seconds * self.time_value))

    def _path(self, a: str, b: str) -> list[JumpLink] | None:
        if (a, b) not in self._paths:  # many ships rank the same pair of systems
            self._paths[a, b] = jump_path(self.links, a, b, self.max_jumps)
        return self._paths[a, b]

    def _distance(self, a: str, b: str) -> float:
        """Straight distance (0 where either end's coordinates are unknown)."""
        here, there = self._where(a), self._where(b)
        return 0.0 if here is None or there is None else distance(here, there)

    def _where(self, waypoint: str) -> tuple[int, int] | None:
        system = system_of(waypoint)
        if system not in self._systems:
            self._systems.add(system)
            cached = self.reader.waypoints(system)
            for w in [] if cached is None else cached.value:
                self.coords.setdefault(w.symbol, (w.x, w.y))
        return self.coords.get(waypoint)


def _fuel_price(reader: Any) -> float:
    """The cheapest FUEL price the cache knows anywhere, else DEFAULT_FUEL_PRICE."""
    prices = [p.purchase_price for p in reader.prices("FUEL")] if hasattr(reader, "prices") else []
    return min(prices, default=DEFAULT_FUEL_PRICE)
