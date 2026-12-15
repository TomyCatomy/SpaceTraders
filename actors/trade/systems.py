"""Which systems a trade plans over: the ship's alone, or (`cross_system`) those our gate links, from the cache."""
from typing import Any

from actors.jump import DEFAULT_JUMP_COOLDOWN, JumpLink, cached_links, jump_systems
from actors.trade.quotes import cached_coords


def trade_links(reader: Any, home: str, cross_system: bool,
                cooldown: int = DEFAULT_JUMP_COOLDOWN) -> list[JumpLink] | None:
    """The jump links to plan with: None for one system (no cross-system, no cache, or no built link known)."""
    if not cross_system or reader is None or not hasattr(reader, "jump_gate"):
        return None
    return cached_links(reader, home, cooldown) or None


def trade_systems(system: str, links: list[JumpLink] | None) -> list[str]:
    """The systems whose markets count: the ship's, and with links every system they touch."""
    return sorted({system, *jump_systems(links or [])})


def trade_coords(reader: Any, systems: list[str], own: dict[str, tuple[int, int]]) -> dict[str, tuple[int, int]]:
    """Every system's cached coordinates, and `own` (those the actor read itself) over them."""
    if reader is None:
        return own
    coords: dict[str, tuple[int, int]] = {}
    for other in systems:
        coords.update(cached_coords(reader, other))
    return coords | own
