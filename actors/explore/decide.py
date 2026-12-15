"""Explore's decision round: send probes on, buy for systems nobody can serve, scout, settle. Returns children."""
from typing import Any

from actors.explore.buying import affordable, price_limit, supply_prices
from actors.explore.graph import candidates, frontier
from actors.explore.moves import arrived, relaunch, send, settle
from actors.explore.state import ExploreState, ProbeRec, Step
from runtime.actor import StepContext
from runtime.state import BaseState

_ONWARD_STEPS = (Step.ARRIVED, Step.SCOUTING, Step.READY)


def _probes(s: ExploreState, role: str, step: Step) -> list[ProbeRec]:
    return sorted((p for p in s.fleet.values() if p.role == role and p.step is step and p.child is None),
                  key=lambda p: p.ship)


def _available(s: ExploreState) -> int:
    """Probes that will be free to claim a system: bought here and not sent yet, and probes still to be bought."""
    onward = sum(1 for p in s.fleet.values() if p.role == "onward" and p.step in _ONWARD_STEPS)
    return onward + sum(p.supply for p in s.fleet.values())


def _buyer(s: ExploreState, yards: dict[str, int], wanted: list[str]) -> ProbeRec | None:
    """A settled probe where probes are sold at a normal price, nearest to the unclaimed systems."""
    here = [p for p in s.fleet.values() if p.role == "stay" and p.step is Step.SETTLED and p.system in yards]
    return min(here, key=lambda p: (_distance(s, p.system, wanted), p.ship), default=None)


def _distance(s: ExploreState, system: str, wanted: list[str]) -> int:
    """Jumps from `system` to the nearest of the unclaimed `wanted` (a large number where none is reachable)."""
    paths = candidates(s, system)
    return min((len(paths[w]) for w in wanted if w in paths), default=10 ** 6)


async def _supply(s: ExploreState, ctx: StepContext, reader: Any) -> None:
    """Unclaimed systems nobody is free to claim: a settled probe at a yard buys probes for them (its leg is
    cancelled; it scouts again afterwards)."""
    wanted = frontier(s)
    unserved = len(wanted) - _available(s)
    if unserved <= 0 or s.buying or (s.supply_after is not None and ctx.clock.now() < s.supply_after):
        return
    limit = price_limit(s, reader)
    yards = supply_prices(s, reader, limit)
    buyer = _buyer(s, yards, wanted)
    count = 0 if buyer is None else min(s.max_probes, unserved, affordable(s, yards[buyer.system]))
    if buyer is None or count <= 0:
        return
    if buyer.child is not None:
        await ctx.supervisor.cancel(buyer.child)
    buyer.child, buyer.supply, buyer.step = None, count, Step.ARRIVED


async def _walker(s: ExploreState, ctx: StepContext, reader: Any) -> list[BaseState]:
    """With nothing to buy for them, unclaimed systems still need a probe: the first settled one goes."""
    yards = supply_prices(s, reader, price_limit(s, reader))
    if not frontier(s) or yards or s.supply_after is not None:
        return []
    walker = next(iter(sorted((p for p in s.fleet.values() if p.role == "stay" and p.step is Step.SETTLED
                               and candidates(s, p.system)), key=lambda p: p.ship)), None)
    if walker is None or _available(s) or s.buying or any(p.step is Step.TRAVELLING for p in s.fleet.values()):
        return []
    if walker.child is not None:
        await ctx.supervisor.cancel(walker.child)
        walker.child = None
    return send(s, walker)


async def decide(s: ExploreState, ctx: StepContext, reader: Any) -> list[BaseState]:
    new: list[BaseState] = []
    for p in _probes(s, "onward", Step.READY):
        new += send(s, p)
    for p in _probes(s, "stay", Step.READY):
        settle(s, p)
    await _supply(s, ctx, reader)
    new += await _walker(s, ctx, reader)
    s.waiting = None
    for p in sorted(s.fleet.values(), key=lambda p: p.ship):
        if p.child is not None:
            continue
        if p.step is Step.ARRIVED:
            new += arrived(s, ctx, reader, p)
        elif p.step is Step.SETTLED:
            new += relaunch(s, p)
    return new
