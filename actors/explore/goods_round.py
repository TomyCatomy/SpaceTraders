"""Each decision round's part of claiming by goods: score the unclaimed systems, and keep listings being read."""
import asyncio
from datetime import timedelta
from typing import Any

from actors.explore.goods import good_values, listings, reach, ring
from actors.explore.graph import open_systems
from actors.explore.listings import ListingsState
from actors.explore.state import ExploreState
from runtime.actor import StepContext
from runtime.state import BaseState

SCORE_EVERY = timedelta(minutes=5)
BATCH = 30  # markets of one `ListingsState`: 5 min at the default pace


def _markets(reader: Any, system: str) -> list[str]:
    return [w.symbol for w in reader.waypoints_with_trait(system, "MARKETPLACE")]


def _links(s: ExploreState) -> dict[str, set[str]]:
    """Both ways along every known connection between built gates."""
    found: dict[str, set[str]] = {}
    for system, gate in s.gates.items():
        for other in gate.links if gate.built else ():
            if (far := s.gates.get(other)) is not None and far.built:
                found.setdefault(system, set()).add(other)
                found.setdefault(other, set()).add(system)
    return found


async def _score(s: ExploreState, reader: Any) -> None:
    rows = reader.good_rows()
    values, (exports, imports), links = good_values(rows), listings(rows), _links(s)
    scores, counted = {}, 0
    for system in sorted(open_systems(s)) if values else []:
        await asyncio.sleep(0)  # let requests go out in between
        wanted = _markets(reader, system)
        if wanted and set(wanted) <= set(reader.markets(system)):
            scores[system] = reach(system, ring(links, system), values, exports, imports)
            counted += len(wanted)
    s.goods_scores, s.goods_per_market = scores, sum(scores.values()) / counted if counted else 0


def _unlisted(s: ExploreState, reader: Any) -> list[str]:
    """The next markets to list: whole systems, those with the most markets first."""
    found: list[str] = []
    wanted = {system: _markets(reader, system) for system in open_systems(s)}
    for system in sorted(wanted, key=lambda system: (-len(wanted[system]), system)):
        known = set(reader.markets(system)) | set(s.unlisted)
        found += [m for m in wanted[system] if m not in known]
        if len(found) >= BATCH:
            break
    return found[:BATCH]


async def goods_scores(s: ExploreState, ctx: StepContext, reader: Any) -> None:
    """Score the unclaimed systems again once `SCORE_EVERY` old (before the round claims any)."""
    now = ctx.clock.now()
    if s.claim_order == "goods" and (s.goods_at is None or now - s.goods_at >= SCORE_EVERY):
        s.goods_at = now
        await _score(s, reader)


async def goods_reads(s: ExploreState, ctx: StepContext, reader: Any) -> list[BaseState]:
    """A batch of listings to read, unless one is being read; with the order or the reads off, stop it."""
    if s.claim_order != "goods" or s.goods_reads_per_minute <= 0:
        if s.listing_child is not None:
            await ctx.supervisor.cancel(s.listing_child)
            s.listing_child, s.goods_at = None, None
        return []
    if s.listing_child is not None or not (markets := _unlisted(s, reader)):
        return []
    child = ListingsState(markets=markets, every=timedelta(minutes=1) / s.goods_reads_per_minute)
    s.listing_child = child.actor_id
    return [child]
