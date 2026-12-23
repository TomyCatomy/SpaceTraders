"""FeedRate from the ledger: what a unit of input delivered to a gate material's maker costs, net.

`recovery_gain` is not measured (0, samples 0): the run feeds almost all the time, so there is no unfed stretch to
compare with, and the makers' activity and our own purchases move with the feeding. `samples` counts observations of
the gain only; a material is in the result only when its `cost_per_unit` was measured.
"""
from collections import Counter
from datetime import datetime, timedelta

from scripts.startup.api import HqClient, LedgerEntry
from scripts.startup.plan import Feed, GatePlan, feed_targets
from scripts.startup.rates.model import FeedRate

FEED_KIND = "supply_plan"  # the actor of a `supply_market` operation
WINDOW = timedelta(hours=6)


def estimate_feeding(entries: list[LedgerEntry], targets: list[Feed]) -> dict[str, FeedRate]:
    """
    Per gate material: (purchases + fuel - sales) / units sold to the makers of its inputs, by the feed operations in
    `entries`. A good is charged at its average purchase price for at most the units sold, so cargo still aboard
    costs nothing yet, and mined units (sold beyond those bought) cost nothing.
    """
    material_of = {(t.market, t.good): t.material for t in targets}
    mine = [e for e in entries if e.actor_kind == FEED_KIND]
    bought, paid, sold, fuel = Counter(), Counter(), Counter(), Counter()  # by good; fuel by operation
    units, revenue, operations = Counter(), Counter(), {}  # units by (material, good), the rest by material
    for e in mine:
        if e.good == "FUEL":
            fuel[e.operation_id or e.actor_id] -= e.amount
        elif e.kind == "PURCHASE":
            bought[e.good] += e.units
            paid[e.good] -= e.amount
        elif e.kind == "SELL" and (material := material_of.get((e.waypoint, e.good))) is not None:
            sold[e.good] += e.units
            units[material, e.good] += e.units
            revenue[material] += e.amount
            operations.setdefault(material, set()).add(e.operation_id or e.actor_id)
    return {material: _rate(material, units, bought, paid, sold, revenue[material],
                            sum(fuel[op] for op in ops))
            for material, ops in operations.items()}


def _rate(material: str, units: Counter, bought: Counter, paid: Counter, sold: Counter, revenue: int,
          fuel: int) -> FeedRate:
    cost, delivered = float(fuel - revenue), 0
    for (owner, good), n in units.items():
        if owner != material:
            continue
        delivered += n
        if bought[good]:
            cost += paid[good] / bought[good] * min(bought[good], sold[good]) * n / sold[good]
    return FeedRate(good=material, recovery_gain=0.0, cost_per_unit=cost / delivered)


async def feed_rates(hq: HqClient, plan: GatePlan, now: datetime, window: timedelta = WINDOW,
                     makers: dict | None = None) -> dict[str, FeedRate]:
    """Each fed gate material's rate over the last `window`."""
    targets = feed_targets(plan, await hq.supply_chain(), makers)
    return estimate_feeding(await hq.ledger(actor_kind=FEED_KIND, since=now - window), targets)
