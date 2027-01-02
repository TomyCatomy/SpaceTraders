"""Explore's decision round: send probes on, move spare ones, buy what none can serve, scout. Returns children."""
import asyncio
from typing import Any

from actors.explore.balance import dispatch, own_need, rebalance, send_on
from actors.explore.buying import ANY_PRICE, supply_prices
from actors.explore.goods_round import goods_reads, goods_scores
from actors.explore.graph import candidates, frontier, one_map
from actors.explore.moves import arrived, relaunch, retune, send, settle
from actors.explore.needs import available, extra, needs
from actors.explore.purchases import assign
from actors.explore.snapshot import ReaderSnapshot
from actors.explore.state import ExploreState, ProbeRec, Step
from runtime.actor import StepContext
from runtime.state import BaseState


def _probes(s: ExploreState, role: str, step: Step) -> list[ProbeRec]:
    return sorted((p for p in s.fleet.values() if p.role == role and p.step is step and p.child is None),
                  key=lambda p: p.ship)


async def _walker(s: ExploreState, ctx: StepContext, reader: Any, need: dict[str, int]) -> list[BaseState]:
    """With nothing to buy for them, unclaimed systems still need a probe: the first settled one goes."""
    if not frontier(s) or supply_prices(s, reader, ANY_PRICE) or s.supply_blocked:
        return []
    walker = next(iter(sorted((p for p in s.fleet.values() if p.role == "stay" and p.step is Step.SETTLED
                               and candidates(s, p.system)), key=lambda p: p.ship)), None)
    if walker is None or available(s, need) or any(p.step is Step.TRAVELLING for p in s.fleet.values()):
        return []
    if walker.child is not None:
        await ctx.supervisor.cancel(walker.child)
        walker.child = None
    return send(s, walker)


def _go_on(s: ExploreState, reader: Any, p: ProbeRec, need: dict[str, int],
           lasting: dict[str, int]) -> list[BaseState]:
    """A new probe its system can read without goes to where one is wanted now, not after the first read."""
    if p.role != "onward" or p.supply or not s.systems[p.system].bought or not extra(s, p, own_need(p, need, lasting)):
        return []
    return dispatch(s, reader, p, need, spare=False) or []


def _arrivals(s: ExploreState, ctx: StepContext, reader: Any, need: dict[str, int],
              lasting: dict[str, int]) -> list[BaseState]:
    new: list[BaseState] = []
    for p in sorted(s.fleet.values(), key=lambda p: p.ship):
        if p.child is None and p.step is Step.ARRIVED:
            new += _go_on(s, reader, p, need, lasting) or arrived(s, ctx, reader, p)
    return new


async def decide(s: ExploreState, ctx: StepContext, reader: Any) -> list[BaseState]:
    with one_map():
        return await _round(s, ctx, reader)


async def _round(s: ExploreState, ctx: StepContext, reader: Any) -> list[BaseState]:
    new: list[BaseState] = []
    reader = ReaderSnapshot(reader)
    s.supply_blocked = {system: until for system, until in s.supply_blocked.items() if until > ctx.clock.now()}
    await retune(s, ctx)
    await goods_scores(s, ctx, reader)
    need = await needs(s, ctx, reader)
    lasting = s.recall(need, ctx.clock.now())
    ready = _probes(s, "onward", Step.READY)  # those bought for elsewhere leave first
    for p in sorted(ready, key=lambda p: p.dest in (None, p.system)):
        new += send_on(s, reader, p, need, lasting)
    for p in _probes(s, "stay", Step.READY):
        settle(s, p)
    trips, parked = await rebalance(s, ctx, reader, need, lasting)
    new += trips
    await asyncio.sleep(0)  # as in `needs`: a round is seconds of work on a large fleet
    s.waiting = None
    await assign(s, ctx, reader, need)
    await asyncio.sleep(0)
    new += _arrivals(s, ctx, reader, need, lasting)  # the buyers order; the others read their yard's price, or scout
    new += await _walker(s, ctx, reader, need)
    for p in sorted(s.fleet.values(), key=lambda p: p.ship):
        if p.child is None and p.step is Step.SETTLED and p.ship not in parked:
            new += relaunch(s, p)
    return new + await goods_reads(s, ctx, reader)
