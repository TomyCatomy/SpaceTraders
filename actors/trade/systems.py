"""
Which systems a trade plans over: the ship's alone, or (`cross_system`) also those it reaches from there through built
jump gates in at most `max_jumps` jumps, to sell in. Everything here reads the cache.

Goods are bought only where the ship is (no flying empty to another system to start): the other systems' quotes are
kept for selling, their sell price lowered by `jump_margin`, so a route there must beat one at home by that much. Their
prices are up to `price_max_age` old when planned and older by the time the ship arrives, after flights and jumps, with
no ship of ours there to see them move; the default 10 % is two transactions of another trader at PRICE_STEP.
"""
import math
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Callable

from actors.jump import JumpLink, cached_links, system_of
from actors.trade.quotes import Quote, cached_coords

MAX_JUMPS = 2  # jumps between buying and selling: live (2026-12-25), where home pays little the best sale is 2 away
JUMP_MARGIN = 0.1  # share of another system's sell price not counted on


@dataclass(frozen=True)
class Reach:
    """The systems to sell in: one link (its jumps' costs summed) and the gates to jump to, per system."""
    links: list[JumpLink]
    vias: dict[str, list[str]]  # system -> gates, in order

    def systems(self, here: str) -> list[str]:
        return sorted({here, *self.vias})

    def routed(self, plans: list) -> list:
        """The plans with the gates their sale is jumped through."""
        return [p.model_copy(update={"via": self.vias.get(system_of(p.sell_market), [])}) for p in plans]


def trade_reach(reader: Any, here: str, cross_system: bool, max_jumps: int = MAX_JUMPS,
                cooldown: int | None = None, links_of: Callable = cached_links) -> Reach:
    """The fewest (then cheapest in ANTIMATTER) jumps from `here` to every system within `max_jumps`; empty without
    cross-system, a cache, or a built link known from here."""
    paths: dict[str, list[JumpLink]] = {here: []}
    if cross_system and reader is not None and hasattr(reader, "jump_gate"):
        frontier = [here]
        for _ in range(max_jumps):
            frontier = _extend(reader, paths, frontier, cooldown, links_of)
    del paths[here]
    return Reach([_joined(p) for p in paths.values()], {s: [link.dest for link in p] for s, p in paths.items()})


def _extend(reader: Any, paths: dict[str, list[JumpLink]], frontier: list[str], cooldown: int | None,
            links_of: Callable) -> list[str]:
    """Add the systems one jump beyond `frontier` to `paths`; they are the next frontier."""
    found: dict[str, list[JumpLink]] = {}
    for start in frontier:
        for link in links_of(reader, start, cooldown):
            origin, dest = link.systems
            path = [*paths[start], link]
            if origin == start and dest not in paths and (dest not in found or _cost(path) < _cost(found[dest])):
                found[dest] = path
    paths.update(found)
    return sorted(found)


def _cost(path: list[JumpLink]) -> int:
    return sum(link.antimatter for link in path)


def _joined(path: list[JumpLink]) -> JumpLink:
    return JumpLink(origin=path[0].origin, dest=path[-1].dest, antimatter=_cost(path),
                    cooldown=sum(link.cooldown for link in path), jumps=len(path))


def unread_gate(reader: Any, system: str) -> str | None:
    """The system's gate, if the cache knows it but never read its connections (no way out would be planned)."""
    if reader is None or not hasattr(reader, "jump_gate"):
        return None
    cached = reader.waypoints(system)
    gate = next((w.symbol for w in (cached.value if cached else []) if w.type == "JUMP_GATE"), None)
    return None if gate is None or reader.jump_gate(gate) is not None else gate


def remaining_via(via: list[str], here: str) -> list[str]:
    """The gates still to jump to from system `here` (all of them before the first jump)."""
    done = next((i for i, gate in enumerate(via) if system_of(gate) == here), None)
    return via if done is None else via[done + 1:]


def discounted(quotes: list[Quote], margin: float) -> list[Quote]:
    """`quotes` with `margin` less to get when selling."""
    keep = 1 - Fraction(str(margin))
    return [q.model_copy(update={"sell_price": math.floor(q.sell_price * keep)}) for q in quotes]


def sell_only(quotes: list[Quote], here: str, margin: float) -> list[Quote]:
    """`quotes` with those of other systems fit only for selling, at `margin` less."""
    return [q if system_of(q.market) == here else
            discounted([q], margin)[0].model_copy(update={"listing": "IMPORT"}) for q in quotes]


def expected_sale(reader: Any, good: str, market: str, planned: int, margin: float) -> int:
    """What a unit is expected to fetch in another system: the plan's figure, or less if a price read since says so."""
    if reader is None or not hasattr(reader, "system_prices"):
        return planned
    seen = [p.sell_price for p in reader.system_prices(system_of(market)) if p.market == market and p.good == good]
    return min([planned, *(math.floor(price * (1 - Fraction(str(margin)))) for price in seen)])


def trade_coords(reader: Any, systems: list[str], own: dict[str, tuple[int, int]]) -> dict[str, tuple[int, int]]:
    """Every system's cached coordinates, and `own` (those the actor read itself) over them."""
    if reader is None:
        return own
    coords: dict[str, tuple[int, int]] = {}
    for other in systems:
        coords.update(cached_coords(reader, other))
    return coords | own
