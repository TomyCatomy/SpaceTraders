"""Where a probe is cheapest to import from: its price there, the jumps, and the time until it arrives (pure)."""
from typing import Any, NamedTuple

from actors.explore.flight import to_gate
from actors.explore.graph import frontier, reachable
from actors.explore.needs import shortfall
from actors.explore.state import ExploreState, Step
from actors.jump import DEFAULT_ANTIMATTER_PRICE, antimatter_price, jump_cooldown


class Offer(NamedTuple):
    cost: float
    system: str


def trip(s: ExploreState, reader: Any, yard: str, dest: str) -> tuple[int, int] | None:
    """(jump fares, seconds) from the yard of `yard` to `dest`; None if a probe cannot get there."""
    if yard == dest:
        return 0, 0
    once = getattr(reader, "once", None)  # a decision's snapshot: one search per yard, until a system is claimed
    paths = reachable(s, yard) if once is None else once((yard, len(s.systems)), lambda: reachable(s, yard))
    path = paths.get(dest)
    if path is None:
        return None
    hops = list(zip([yard, *path], path))
    fares = sum(antimatter_price(reader, s.gates[a].gate) or DEFAULT_ANTIMATTER_PRICE for a, _ in hops)
    cooldowns = sum(jump_cooldown(reader, s.gates[a].gate, s.gates[b].gate) for a, b in hops[:-1])
    return fares, to_gate(reader, yard, s.gates[yard].gate) + cooldowns


def import_cost(s: ExploreState, reader: Any, yard: str, price: int, dest: str, wait: int = 0) -> float | None:
    """What a probe bought in `yard` costs by the time it is in `dest`, `wait`: the seconds its buyer takes to the
    yard; None if it cannot get there."""
    journey = trip(s, reader, yard, dest)
    return None if journey is None else price + journey[0] + s.probe_time_value * (wait + journey[1])


def destinations(s: ExploreState, need: dict[str, int]) -> list[str]:
    """Where probes are wanted: once per probe a system is short, then the unclaimed ones; without those that a
    probe already bought (or ordered) was chosen for."""
    wanted = [system for system, count in shortfall(s, need).items() for _ in range(count)] + frontier(s)
    waiting = [p for p in s.fleet.values() if p.step not in (Step.TRAVELLING, Step.LOST)]
    for system in [p.dest for p in waiting] + [d for p in waiting for d in p.supply_for]:
        if system in wanted:
            wanted.remove(system)
    return wanted


def escalated(s: ExploreState, price: int, k: int) -> int:
    """The price of a yard's probe after `k` more were bought there (each purchase raises it by `price_step`)."""
    return round(price * (1 + s.price_step) ** k)


def _pending(s: ExploreState, yards: dict[str, int]) -> dict[str, int]:
    """Probes each yard is already asked for."""
    return {yard: sum(p.ordering or p.supply for p in s.fleet.values() if p.system == yard) for yard in yards}


def _offers(s: ExploreState, reader: Any, dest: str, asking: dict[str, int], waits: dict[str, int]) -> list[Offer]:
    costs = [(import_cost(s, reader, yard, price, dest, waits.get(yard, 0)), yard) for yard, price in asking.items()]
    return sorted(Offer(cost, yard) for cost, yard in costs if cost is not None)


def _order(yard: str, found: list[tuple[str, int | None]], size: int) -> tuple[list[str], int | None]:
    """A yard's next order, its own system's probes first, and the most to pay for one: where the last (dearest)
    purchase of it would tie with the next source; None where that one has no other."""
    dests = sorted((dest for dest, _ in found), key=lambda dest: dest != yard)[:size]
    return dests, found[len(dests) - 1][1]


def plan(s: ExploreState, reader: Any, dests: list[str], yards: dict[str, int],
         waits: dict[str, int] | None = None) -> dict[str, tuple[list[str], int | None]]:
    """Yard system -> (where the probes of its next order go, the most to pay for one). Each destination in turn
    goes to the yard it is cheapest from at that yard's price by then; orders hold at most `max_probes`."""
    taken = _pending(s, yards)
    found: dict[str, list[tuple[str, int | None]]] = {}
    for dest in dests:
        asking = {yard: escalated(s, price, taken[yard]) for yard, price in yards.items()}
        offers = _offers(s, reader, dest, asking, waits or {})
        if not offers:
            continue
        yard = offers[0].system
        cap = None if len(offers) < 2 else asking[yard] + int(offers[1].cost - offers[0].cost)
        found.setdefault(yard, []).append((dest, cap))
        taken[yard] += 1
    return {yard: _order(yard, wanted, s.max_probes) for yard, wanted in found.items()}
