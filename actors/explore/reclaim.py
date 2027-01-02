"""A probe an order under way elsewhere was to send to a system that sells one cheaper and sooner itself."""
from typing import Any

from actors.explore.source import import_cost, trip
from actors.explore.state import ExploreState, ProbeRec
from runtime.actor import StepContext


def _bought(ctx: StepContext, p: ProbeRec) -> int:
    """How many ships the running order of `p` has bought: those are on their way."""
    order = None if ctx.supervisor is None or p.child is None else ctx.supervisor.get(p.child)
    return 0 if order is None else len(order.bought)


def reclaimable(s: ExploreState, ctx: StepContext, reader: Any, system: str, yards: dict[str, int],
                waits: dict[str, int]) -> list[tuple[ProbeRec, int, int]]:
    """(buyer, place in its `supply_for`, the local price it would tie at) of each probe not yet bought for `system`
    where buying in `system` is no dearer and no slower."""
    found: list[tuple[ProbeRec, int, int]] = []
    for p in s.fleet.values():
        journey = None if not p.ordering or p.system == system or p.system not in yards else \
            trip(s, reader, p.system, system)
        if journey is None:
            continue
        (fares, seconds), there = journey, waits.get(p.system, 0)
        if yards[system] > yards[p.system] + fares or waits.get(system, 0) > there + seconds:
            continue
        tie = import_cost(s, reader, p.system, yards[p.system], system, there) - s.probe_time_value * waits[system]
        found += [(p, n, int(tie)) for n, dest in enumerate(p.supply_for) if dest == system and n >= _bought(ctx, p)]
    return found


def give_up(taken: list[tuple[ProbeRec, int, int]]) -> None:
    """Those probes are no longer meant for that system: they go where else one is wanted."""
    for p, n, _ in taken:
        p.supply_for = [*p.supply_for[:n], "", *p.supply_for[n + 1:]]
