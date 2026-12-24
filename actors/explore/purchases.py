"""Who buys what this round: each wanted probe from its cheapest yard, in small orders (marks the buyers)."""
from typing import Any

from actors.explore.buying import affordable, price_limit, wanted_now
from actors.explore.moves import buy_turn
from actors.explore.source import destinations, plan
from actors.explore.state import ExploreState, ProbeRec, Step
from actors.explore.yards import price_pending, sources
from runtime.actor import StepContext


def _free(p: ProbeRec) -> bool:
    """Not ordering already, and here: parked, just arrived, or reading the system (its leg can wait)."""
    if p.supply or p.ordering or p.pricing:
        return False
    return p.step in (Step.SETTLED, Step.SCOUTING) or (p.step is Step.ARRIVED and p.child is None)


def _buyer(s: ExploreState, system: str) -> ProbeRec | None:
    """A probe in `system` free to buy (the one that claimed it first)."""
    here = [p for p in s.fleet.values() if p.system == system and _free(p)]
    return min(here, key=lambda p: (p.role != "stay", p.ship), default=None)


def _size(s: ExploreState, system: str) -> int:
    """The most the next order in `system` asks for."""
    if s.probes_per_system is None or s.systems[system].bought:
        return s.max_probes
    return min(s.max_probes, s.probes_per_system)


def _max_price(s: ExploreState, reader: Any, price: int, cap: int | None) -> int | None:
    """Up to where the next source would be cheaper; with no other, the normal price limit, unless this yard is
    known to ask more (then any price)."""
    if cap is not None:
        return cap
    limit = price_limit(s, reader)
    return limit if price <= limit else None


def _credits_left(s: ExploreState, yards: dict[str, int]) -> int | None:
    """The credits, less what the orders under way will spend."""
    if s.credits is None:
        return None
    return s.credits - sum((p.ordering or p.supply) * yards.get(p.system, 0) for p in s.fleet.values())


async def assign(s: ExploreState, ctx: StepContext, reader: Any, need: dict[str, int]) -> None:
    """Probes no free one can serve: each yard's buyer gets an order for those it is the cheapest source of (its leg
    is cancelled; it scouts again afterwards). What does not fit in an order waits for the next round."""
    unserved = wanted_now(s, need)
    if unserved <= 0:
        return
    yards, pending = sources(s, reader), price_pending(s, reader)
    dests = [d for d in destinations(s, need)[-unserved:] if d not in pending]
    left = _credits_left(s, yards)
    for system, (wanted, cap) in plan(s, reader, dests, yards).items():
        buyer = _buyer(s, system)
        count = min(len(wanted), _size(s, system), affordable(left, yards[system]))
        if buyer is None or count <= 0 or not buy_turn(s, ctx, system):
            continue
        if buyer.child is not None:
            await ctx.supervisor.cancel(buyer.child)
        left = None if left is None else left - count * yards[system]
        buyer.child, buyer.supply, buyer.step = None, count, Step.ARRIVED
        buyer.supply_cap, buyer.supply_for = _max_price(s, reader, yards[system], cap), wanted[:count]
