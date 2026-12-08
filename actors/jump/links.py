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

    @property
    def systems(self) -> tuple[str, str]:
        return system_of(self.origin), system_of(self.dest)


def link_between(links: Iterable[JumpLink], a: str, b: str) -> JumpLink | None:
    """The direct jump from system `a` to system `b`, if any (one jump only: no routes through other systems)."""
    return next((link for link in links if link.systems == (a, b)), None)


def jump_systems(links: Iterable[JumpLink]) -> list[str]:
    """Every system the links touch, sorted."""
    return sorted({system for link in links for system in link.systems})
