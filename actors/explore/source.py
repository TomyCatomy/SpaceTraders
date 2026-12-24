"""Where a probe is cheapest to import from: its price there, the jumps, and the time it takes to arrive (pure)."""
import math
from typing import Any, NamedTuple

from actors.explore.graph import frontier, reachable
from actors.explore.needs import shortfall
from actors.explore.state import PROBE, ExploreState, Step
from actors.jump import DEFAULT_ANTIMATTER_PRICE, antimatter_price, jump_cooldown
from actors.routing.formulas import travel_seconds

PROBE_SPEED = 9


class Offer(NamedTuple):
    cost: float
    system: str


def _to_gate(reader: Any, system: str, gate: str) -> int:
    """Seconds from the cheapest probe shipyard of `system` to its gate (0 where not known)."""
    known = reader.waypoints(system)
    coords = {} if known is None else {w.symbol: (w.x, w.y) for w in known.value}
    yards = [p.shipyard for p in reader.ship_prices(PROBE, system=system)]
    if not yards or yards[0] not in coords or gate not in coords:
        return 0
    return travel_seconds(math.dist(coords[yards[0]], coords[gate]), PROBE_SPEED)


def import_cost(s: ExploreState, reader: Any, yard: str, price: int, dest: str) -> float | None:
    """What a probe bought in `yard` costs by the time it is in `dest`; None if it cannot get there."""
    if yard == dest:
        return price
    path = reachable(s, yard).get(dest)
    if path is None:
        return None
    hops = list(zip([yard, *path], path))
    fares = sum(antimatter_price(reader, s.gates[a].gate) or DEFAULT_ANTIMATTER_PRICE for a, _ in hops)
    cooldowns = sum(jump_cooldown(reader, s.gates[a].gate, s.gates[b].gate) for a, b in hops[:-1])
    return price + fares + s.probe_time_value * (_to_gate(reader, yard, s.gates[yard].gate) + cooldowns)


def destinations(s: ExploreState, need: dict[str, int]) -> list[str]:
    """Where probes are wanted: once per probe a system is short, then the unclaimed ones; without those that a
    probe already bought (or ordered) was chosen for."""
    wanted = [system for system, count in shortfall(s, need).items() for _ in range(count)] + frontier(s)
    waiting = [p for p in s.fleet.values() if p.step not in (Step.TRAVELLING, Step.LOST)]
    for system in [p.dest for p in waiting] + [d for p in waiting for d in p.supply_for]:
        if system in wanted:
            wanted.remove(system)
    return wanted


def _cap(offers: list[Offer], price: int) -> int | None:
    """The most to pay at the cheapest yard before the next one is cheaper; None where there is no other."""
    return None if len(offers) < 2 else price + int(offers[1].cost - offers[0].cost)


def plan(s: ExploreState, reader: Any, dests: list[str],
         yards: dict[str, int]) -> dict[str, tuple[list[str], int | None]]:
    """Yard system -> (where the probes to buy there go, the most to pay for one), each destination from its
    cheapest yard."""
    found: dict[str, tuple[list[str], int | None]] = {}
    for dest in dests:
        costs = [(import_cost(s, reader, yard, price, dest), yard) for yard, price in yards.items()]
        offers = sorted(Offer(cost, yard) for cost, yard in costs if cost is not None)
        if not offers:
            continue
        yard = offers[0].system
        served, cap = found.get(yard, ([], None))
        caps = [c for c in (cap, _cap(offers, yards[yard])) if c is not None]
        found[yard] = [*served, dest], min(caps, default=None)
    return found
