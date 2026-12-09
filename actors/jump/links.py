"""Jump links between gates, with what a jump costs: pure, for planners and views."""
from typing import Iterable

from pydantic import BaseModel

# One ANTIMATTER per jump, bought at the origin gate's market: about 5,057 credits live at X1-AN9-I59 (2026-12-08).
DEFAULT_ANTIMATTER_PRICE = 5_000


# Reactor cooldown after a jump, in seconds. NOT measured live yet: replace it with the `cooldown.totalSeconds` of a
# real jump (it may depend on the distance between the systems). Planners value it at their time value.
DEFAULT_JUMP_COOLDOWN = 600


def system_of(waypoint: str) -> str:
    """The system of a waypoint symbol: "X1-DG43-B7" -> "X1-DG43"."""
    return "-".join(waypoint.split("-")[:2])


class JumpLink(BaseModel):
    """A jump from the gate `origin` to the connected gate `dest` (another system), both built."""
    origin: str
    dest: str
    antimatter: int = DEFAULT_ANTIMATTER_PRICE  # credits per jump (the origin gate's ANTIMATTER price)
    cooldown: int = DEFAULT_JUMP_COOLDOWN  # seconds before the ship can jump again
    jumps: int = 1  # more: a path through other systems' gates (`multi_jump_links`), its costs summed

    @property
    def systems(self) -> tuple[str, str]:
        return system_of(self.origin), system_of(self.dest)


def link_between(links: Iterable[JumpLink], a: str, b: str) -> JumpLink | None:
    """The direct jump from system `a` to system `b`, if any (one jump only: no routes through other systems)."""
    return next((link for link in links if link.systems == (a, b)), None)


def jump_systems(links: Iterable[JumpLink]) -> list[str]:
    """Every system the links touch, sorted."""
    return sorted({system for link in links for system in link.systems})


def multi_jump_links(links: Iterable[JumpLink], max_jumps: int = 2) -> list[JumpLink]:
    """`links` plus, for each pair of systems no shorter path joins, the cheapest (in ANTIMATTER) path of up to
    `max_jumps` jumps as one link: a system has one gate, so a path's jumps follow one another at its middle gates
    with no flight in between; its ANTIMATTER and cooldowns are summed."""
    direct = list(links)
    best = {link.systems: link for link in direct}
    frontier = direct
    for _ in range(max_jumps - 1):
        frontier = _longer(frontier, direct, best)
        best.update({path.systems: path for path in frontier})
    return list(best.values())


def _longer(frontier: list[JumpLink], direct: list[JumpLink],
            best: dict[tuple[str, str], JumpLink]) -> list[JumpLink]:
    """The cheapest path one jump longer than `frontier`'s to each pair of systems `best` has none for."""
    found: dict[tuple[str, str], JumpLink] = {}
    for path in (_joined(a, b) for a in frontier for b in direct if a.systems[1] == b.systems[0]):
        pair = path.systems
        fresh = pair[0] != pair[1] and pair not in best
        if fresh and (pair not in found or path.antimatter < found[pair].antimatter):
            found[pair] = path
    return list(found.values())


def _joined(a: JumpLink, b: JumpLink) -> JumpLink:
    return JumpLink(origin=a.origin, dest=b.dest, antimatter=a.antimatter + b.antimatter,
                    cooldown=a.cooldown + b.cooldown, jumps=a.jumps + b.jumps)
