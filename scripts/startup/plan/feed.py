"""What to feed the makers (pure): per market and input good, from the plan and the supply chain."""
import math
from dataclasses import dataclass
from datetime import datetime

from models.systems.supply_chain import SupplyChain
from scripts.startup.plan.build import source_of
from scripts.startup.plan.model import BUY, EXTRACT, GatePlan
from scripts.startup.plan.schedule import rate


@dataclass(frozen=True)
class Feed:
    market: str  # the maker to supply
    good: str  # the input
    source: str  # EXTRACT (divert our mining) or BUY (capped loss)
    material: str  # the gate material it is for

    @property
    def key(self) -> str:
        return f"feed:{self.market}:{self.good}"


def feed_targets(plan: GatePlan, chain: SupplyChain | None) -> list[Feed]:
    """Every input of every material at its maker; a bought input's own raw inputs go to that input's maker (IRON_ORE
    to where IRON is made, which keeps it cheap). Materials or inputs without a known maker are left out."""
    out: list[Feed] = []
    for material in plan.materials:
        if material.maker is None:
            continue
        for item in material.inputs:
            out.append(Feed(material.maker.market, item.good, item.source, material.good))
            if item.source == BUY and item.maker is not None and chain is not None:
                out += [Feed(item.maker.market, raw, EXTRACT, material.good) for raw in chain.inputs(item.good)
                        if source_of(raw, chain) == EXTRACT]
    return list(dict.fromkeys(out))


def feed_units(feed: Feed, remaining: int, plan: GatePlan, now: datetime, hours: float, window: float,
               cap: int) -> int:
    """One window's worth: the units per hour the material still needs to meet the deadline (one input unit per unit
    made: a guess), bounded by `cap`."""
    per_hour = rate(remaining, plan, now, hours)
    return max(1, min(cap, math.ceil(per_hour * window / 3600)))
