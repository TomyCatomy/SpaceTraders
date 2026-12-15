"""Extraction operations in other systems: the jump route to the contract and what it costs (feeds sourcing.py)."""
from dataclasses import dataclass
from typing import Any

from actors.jump import JumpLink, jump_path, known_links
from actors.routing import distance, travel_seconds
from actors.trade import cached_coords

MAX_JUMPS = 3  # routes of at most this many jumps (the planner's jump_path limit)


@dataclass(frozen=True)
class Route:
    """The way from an operation's system to the contract's and back: the jumps there (`out`, in order) and back."""
    out: tuple[JumpLink, ...]
    back: tuple[JumpLink, ...]

    @property
    def via(self) -> list[str]:
        """The gates a ship jumps to in turn on the way to the contract (TravelTo `via`)."""
        return [link.dest for link in self.out]

    @property
    def return_via(self) -> list[str]:
        return [link.dest for link in self.back]

    @property
    def jump_cost(self) -> float:
        """ANTIMATTER credits of one round trip: both ways, every jump."""
        return float(sum(link.antimatter for link in (*self.out, *self.back)))

    @property
    def jump_seconds(self) -> int:
        """Reactor cooldowns on the way there (the ship waits them out before the next jump or flight)."""
        return sum(link.cooldown for link in self.out)


def reachable_links(reader: Any, start: str, max_jumps: int = MAX_JUMPS) -> list[JumpLink]:
    """The jump links between the systems up to `max_jumps` jumps from `start` that the cache knows built."""
    seen, frontier, found = {start}, [start], {}
    for _ in range(max_jumps):
        links = known_links(reader, frontier)
        found.update({(link.origin, link.dest): link for link in links})
        frontier = sorted({system for link in links for system in link.systems} - seen)
        seen.update(frontier)
        if not frontier:
            break
    return list(found.values())


def route_between(links: list[JumpLink], op_system: str, contract_system: str) -> Route | None:
    """The route there and back, None if the links join the systems in neither direction (or not within MAX_JUMPS)."""
    out = jump_path(links, op_system, contract_system, MAX_JUMPS)
    back = jump_path(links, contract_system, op_system, MAX_JUMPS)
    return Route(tuple(out), tuple(back)) if out and back else None


def lead_seconds(route: Route, reader: Any, op_system: str, site: str, dest: str,
                 dest_coords: dict[str, tuple[int, int]], speed: int) -> float:
    """From the site to the contract's drop-off: fly to the operation system's gate, jump (cooldowns), fly from the
    last gate to the drop-off. 0 for a leg whose coordinates are not known."""
    here = cached_coords(reader, op_system)
    first, last = route.out[0].origin, route.out[-1].dest
    seconds = float(route.jump_seconds)
    if site in here and first in here:
        seconds += travel_seconds(distance(here[site], here[first]), max(1, speed))
    if last in dest_coords and dest in dest_coords:
        seconds += travel_seconds(distance(dest_coords[last], dest_coords[dest]), max(1, speed))
    return seconds
