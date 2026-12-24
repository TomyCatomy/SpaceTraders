"""Explore's decision round: send probes on, move spare ones, buy what none can serve, scout. Returns children."""
from typing import Any

from actors.explore.balance import dispatch, rebalance, send_on
from actors.explore.buying import ANY_PRICE, affordable, supply_prices, wanted_now, yard_prices
from actors.explore.graph import candidates, frontier
from actors.explore.moves import arrived, buy_turn, relaunch, send, settle
from actors.explore.needs import available, extra, needs
from actors.explore.source import destinations, plan
from actors.explore.state import ExploreState, ProbeRec, Step
from runtime.actor import StepContext
from runtime.state import BaseState


def _probes(s: ExploreState, role: str, step: Step) -> list[ProbeRec]:
    return sorted((p for p in s.fleet.values() if p.role == role and p.step is step and p.child is None),
                  key=lambda p: p.ship)


def _buyer(s: ExploreState, system: str) -> ProbeRec | None:
    """A settled probe in `system` (the one that claimed it first)."""
    here = [p for p in s.fleet.values() if p.step is Step.SETTLED and p.system == system]
    return min(here, key=lambda p: (p.role != "stay", p.ship), default=None)


async def _supply(s: ExploreState, ctx: StepContext, reader: Any, need: dict[str, int]) -> None:
    """Unclaimed or short systems no probe of ours is free to serve: each gets one from the yard it is cheapest to
    import from, bought by a settled probe there (its leg is cancelled; it scouts again afterwards)."""
    unserved = wanted_now(s, need)
    if unserved <= 0:
        return
    yards = yard_prices(s, reader)
    for system, (dests, cap) in plan(s, reader, destinations(s, need)[-unserved:], yards).items():
        buyer = _buyer(s, system)
        count = min(len(dests), affordable(s, yards[system]))
        count = count if s.max_probes is None else min(count, s.max_probes)
        if buyer is None or count <= 0 or not buy_turn(s, ctx, system):
            continue
        if buyer.child is not None:
            await ctx.supervisor.cancel(buyer.child)
        buyer.child, buyer.supply, buyer.supply_cap, buyer.step = None, count, cap, Step.ARRIVED
        buyer.supply_for = dests[:count]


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


def _go_on(s: ExploreState, reader: Any, p: ProbeRec, need: dict[str, int]) -> list[BaseState]:
    """A new probe its system can read without goes to where one is wanted now, not after the first read."""
    if p.role != "onward" or p.supply or not s.systems[p.system].bought or not extra(s, p, need):
        return []
    return dispatch(s, reader, p, need, spare=False) or []


def _arrivals(s: ExploreState, ctx: StepContext, reader: Any, need: dict[str, int]) -> list[BaseState]:
    new: list[BaseState] = []
    for p in sorted(s.fleet.values(), key=lambda p: p.ship):
        if p.child is None and p.step is Step.ARRIVED:
            new += _go_on(s, reader, p, need) or arrived(s, ctx, reader, p, need)
    return new


async def decide(s: ExploreState, ctx: StepContext, reader: Any) -> list[BaseState]:
    new: list[BaseState] = []
    s.supply_blocked = {system: until for system, until in s.supply_blocked.items() if until > ctx.clock.now()}
    need = needs(s, ctx, reader)
    ready = _probes(s, "onward", Step.READY)  # those bought for elsewhere leave first
    for p in sorted(ready, key=lambda p: p.dest in (None, p.system)):
        new += send_on(s, reader, p, need)
    for p in _probes(s, "stay", Step.READY):
        settle(s, p)
    trips, parked = await rebalance(s, ctx, reader, need)
    new += trips
    s.waiting = None
    new += _arrivals(s, ctx, reader, need)  # first: a probe at a cheap yard buys there, not one imported
    await _supply(s, ctx, reader, need)
    new += await _walker(s, ctx, reader, need)
    new += _arrivals(s, ctx, reader, need)  # the buyers just chosen
    for p in sorted(s.fleet.values(), key=lambda p: p.ship):
        if p.child is None and p.step is Step.SETTLED and p.ship not in parked:
            new += relaunch(s, p)
    return new
