"""Explore's decision round: send probes on, move spare ones, buy what none can serve, scout. Returns children."""
from typing import Any

from actors.explore.balance import dispatch, rebalance, send_on
from actors.explore.buying import affordable, price_limit, supply_prices, wanted_now
from actors.explore.graph import candidates, frontier, reachable
from actors.explore.moves import arrived, buy_turn, relaunch, send, settle
from actors.explore.needs import available, extra, needs, shortfall
from actors.explore.state import ExploreState, ProbeRec, Step
from runtime.actor import StepContext
from runtime.state import BaseState


def _probes(s: ExploreState, role: str, step: Step) -> list[ProbeRec]:
    return sorted((p for p in s.fleet.values() if p.role == role and p.step is step and p.child is None),
                  key=lambda p: p.ship)


def _buyer(s: ExploreState, yards: dict[str, int], wanted: list[str]) -> ProbeRec | None:
    """A settled probe where probes are sold at a normal price, nearest to the unclaimed systems."""
    here = [p for p in s.fleet.values() if p.role == "stay" and p.step is Step.SETTLED and p.system in yards]
    return min(here, key=lambda p: (_distance(s, p.system, wanted), p.ship), default=None)


def _distance(s: ExploreState, system: str, wanted: list[str]) -> int:
    """Jumps from `system` to the nearest of the unclaimed `wanted` (a large number where none is reachable)."""
    paths = reachable(s, system)
    return min((len(paths[w]) for w in wanted if w in paths), default=10 ** 6)


async def _supply(s: ExploreState, ctx: StepContext, reader: Any, need: dict[str, int]) -> None:
    """Unclaimed or short systems no probe of ours is free to serve: a settled probe at a yard buys probes for them
    (its leg is cancelled; it scouts again afterwards)."""
    wanted = [*frontier(s), *shortfall(s, need)]
    unserved = wanted_now(s, need)
    if unserved <= 0 or (s.supply_after is not None and ctx.clock.now() < s.supply_after):
        return
    limit = price_limit(s, reader)
    yards = supply_prices(s, reader, limit)
    buyer = _buyer(s, yards, wanted)
    count = 0 if buyer is None else min(unserved, affordable(s, yards[buyer.system]))
    count = count if s.max_probes is None else min(count, s.max_probes)
    if buyer is None or count <= 0 or not buy_turn(s, ctx, buyer.system):
        return
    if buyer.child is not None:
        await ctx.supervisor.cancel(buyer.child)
    buyer.child, buyer.supply, buyer.step = None, count, Step.ARRIVED


async def _walker(s: ExploreState, ctx: StepContext, reader: Any, need: dict[str, int]) -> list[BaseState]:
    """With nothing to buy for them, unclaimed systems still need a probe: the first settled one goes."""
    yards = supply_prices(s, reader, price_limit(s, reader))
    if not frontier(s) or yards or s.supply_after is not None:
        return []
    walker = next(iter(sorted((p for p in s.fleet.values() if p.role == "stay" and p.step is Step.SETTLED
                               and candidates(s, p.system)), key=lambda p: p.ship)), None)
    if walker is None or available(s, need) or any(p.step is Step.TRAVELLING for p in s.fleet.values()):
        return []
    if walker.child is not None:
        await ctx.supervisor.cancel(walker.child)
        walker.child = None
    return send(s, walker)


def _go_on(s: ExploreState, reader: Any, p: ProbeRec, need: dict[str, int]) -> list[BaseState]:
    """A new probe its system can read without goes to where one is wanted now, not after the first read."""
    if p.role != "onward" or p.supply or not s.systems[p.system].bought or not extra(s, p, need):
        return []
    return dispatch(s, reader, p, need, spare=False) or []


async def decide(s: ExploreState, ctx: StepContext, reader: Any) -> list[BaseState]:
    new: list[BaseState] = []
    need = needs(s, ctx, reader)
    for p in _probes(s, "onward", Step.READY):
        new += send_on(s, reader, p, need)
    for p in _probes(s, "stay", Step.READY):
        settle(s, p)
    trips, parked = await rebalance(s, ctx, reader, need)
    new += trips
    await _supply(s, ctx, reader, need)
    new += await _walker(s, ctx, reader, need)
    s.waiting = None
    for p in sorted(s.fleet.values(), key=lambda p: p.ship):
        if p.child is not None:
            continue
        if p.step is Step.ARRIVED:
            new += _go_on(s, reader, p, need) or arrived(s, ctx, reader, p, need)
        elif p.step is Step.SETTLED and p.ship not in parked:
            new += relaunch(s, p)
    return new
