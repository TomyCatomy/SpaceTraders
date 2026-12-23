"""What to feed the makers (pure): per market and input good, from the plan and the supply chain."""
import math
from dataclasses import dataclass
from datetime import datetime

from scripts.startup.api import SupplyChain
from scripts.startup.plan.build import pick_maker
from scripts.startup.plan.model import AUTO, BUY, EXTRACT, GatePlan, Maker
from scripts.startup.plan.schedule import low, rate
from scripts.startup.plan.tree import Walk


@dataclass(frozen=True)
class Feed:
    market: str  # the maker to supply
    good: str  # the input
    source: str  # EXTRACT (divert our mining) or BUY (capped loss)
    material: str  # the gate material it is for
    depth: int = 1  # steps down the chain from that material

    @property
    def key(self) -> str:
        return f"feed:{self.market}:{self.good}"


def feed_targets(plan: GatePlan, chain: SupplyChain | None, makers: dict[str, list[Maker]] | None = None,
                 needs: dict[str, int] | None = None) -> list[Feed]:
    """Every input of every material at its maker, and so on down the whole chain (`tree.Walk`): the makers are the
    markets' current ones (`makers`), else the plan's. Materials without a known maker, or with nothing left in
    `needs`, are left out."""
    if chain is None:
        return [Feed(m.maker.market, i.good, i.source, m.good) for m in plan.materials
                if m.maker and (needs is None or needs.get(m.good, 0) > 0) for i in m.inputs]
    walk = Walk(plan, chain, makers or {})
    for material in plan.materials:
        maker = pick_maker(walk.makers.get(material.good, [])) or material.maker
        if maker is not None and (needs is None or needs.get(material.good, 0) > 0):
            walk.down(material.good, maker.market, material.good, 1)
    return [Feed(market, good, *rest) for (market, good), rest in walk.found.items()]


def feed_units(feed: Feed, remaining: int, plan: GatePlan, now: datetime, hours: float, window: float,
               cap: int) -> int:
    """One window's worth: the units per hour the material still needs to meet the deadline (one input unit per unit
    made: a guess), bounded by `cap`."""
    per_hour = rate(remaining, plan, now, hours)
    return max(1, min(cap, math.ceil(per_hour * window / 3600)))


def feed_source(feed: Feed, mined: bool, traders: dict[str, tuple[bool, str | None]], pause_at: str) -> str | None:
    """
    How this feed gets its good. A bought input is bought. A raw one is mined; buying supplements the mining: alone
    ("buy") while no site yields it yet, beside it ("auto": the sourcing rule splits) while the market fed is still
    short of it (supply at or below `pause_at`). None: nothing yields it yet and no other market sells it.
    `traders`: market -> (sells the good, its supply of it).
    """
    if feed.source == BUY:
        return BUY
    sold = any(sells for market, (sells, _) in traders.items() if market != feed.market)
    if not mined:
        return BUY if sold else None
    short = low(traders.get(feed.market, (False, None))[1], pause_at)
    return AUTO if sold and short else EXTRACT
