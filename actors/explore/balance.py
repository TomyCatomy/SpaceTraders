"""Where a free probe goes: a system short of probes, else an unclaimed one; spare ones are parked. Spare: not needed
where it is all the time `need_history.py` looks back."""
import asyncio
from typing import Any

from actors.explore.buying import price_limit, supply_prices
from actors.explore.graph import best, candidates, gates_of, hops, reachable
from actors.explore.moves import send, settle
from actors.explore.needs import holders, shortfall, surplus
from actors.explore.state import PROBE, ExploreState, ProbeRec, Step
from actors.jump import DEFAULT_ANTIMATTER_PRICE
from actors.travel import TravelState
from runtime.actor import StepContext
from runtime.state import BaseState


def _worth(s: ExploreState, reader: Any, jumps: int, target: str) -> bool:
    """Whether flying a probe `jumps` jumps costs no more than buying one and jumping it from the nearest yard."""
    prices = [p.purchase_price for p in reader.ship_prices(PROBE)]
    yards = supply_prices(s, reader, price_limit(s, reader))
    if not prices or not yards:
        return True
    near = hops(s, yards, target)
    return near is None or jumps * DEFAULT_ANTIMATTER_PRICE <= min(prices) + near * DEFAULT_ANTIMATTER_PRICE


def _move(s: ExploreState, p: ProbeRec, target: str, path: list[str]) -> list[BaseState]:
    trip = TravelState(ship=p.ship, dest=s.gates[target].gate, dock=False, allow_jump=True, via=gates_of(s, path))
    p.step, p.role, p.target, p.child, p.dest = Step.TRAVELLING, "stay", target, trip.actor_id, None
    return [trip]


def dispatch(s: ExploreState, reader: Any, p: ProbeRec, need: dict[str, int], spare: bool) -> list[BaseState] | None:
    """Send `p` where a probe is missing, else to an unclaimed system; None if there is nowhere (for a `spare`
    probe: nowhere worth the jumps)."""
    paths = reachable(s, p.system)
    short = [t for t in shortfall(s, need) if t != p.system and t in paths and s.gates[t].gate]
    target = p.dest if p.dest in short else min(short, key=lambda t: (len(paths[t]), t), default=None)
    if p.dest in candidates(s, p.system):
        return send(s, p)
    if target is not None and (not spare or _worth(s, reader, len(paths[target]), target)):
        return _move(s, p, target, paths[target])
    claims = candidates(s, p.system)
    target = best(s, claims)
    if target is not None and (not spare or _worth(s, reader, len(claims[target]), target)):
        return send(s, p)
    return None


def own_need(p: ProbeRec, need: dict[str, int], lasting: dict[str, int]) -> dict[str, int]:
    """What says whether a new probe may leave the system it is in: one bought for that system is its own already."""
    return lasting if p.dest == p.system else need


def send_on(s: ExploreState, reader: Any, p: ProbeRec, need: dict[str, int],
            lasting: dict[str, int]) -> list[BaseState]:
    """An onward probe whose system is read: it stays if that system lacks it, else goes where one is wanted."""
    if own_need(p, need, lasting).get(p.system, 0) >= len(holders(s, p.system)):
        settle(s, p)
        return []
    found = dispatch(s, reader, p, need, spare=False)
    if found is None:
        settle(s, p)
    return found or []


async def rebalance(s: ExploreState, ctx: StepContext, reader: Any, need: dict[str, int],
                    lasting: dict[str, int]) -> tuple[list[BaseState], set[str]]:
    """Probes spare for long (beyond `lasting`) move where one is wanted now (`need`); the others stop scouting.
    -> (trips, ships left parked)."""
    trips: list[BaseState] = []
    parked: set[str] = set()
    for p in surplus(s, lasting):
        await asyncio.sleep(0)  # hundreds of spare probes: let requests go out in between
        leg = p.child
        found = dispatch(s, reader, p, need, spare=True)
        if found is None:
            parked.add(p.ship)
            p.child = None
        trips += found or []
        if leg is not None:
            await ctx.supervisor.cancel(leg)
    return trips, parked
