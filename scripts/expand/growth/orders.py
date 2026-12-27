"""Which freighter orders are still unpaid; the ones that ended without buying are forgotten."""
from datetime import timedelta

from scripts.expand.config import ExpandConfig
from scripts.expand.growth_record import Growth
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look

KEPT = timedelta(hours=2)


async def settle_orders(hq: ExpandHq, look: Look, g: Growth, cfg: ExpandConfig, running: bool) -> int:
    """Ships ordered and not bought yet, by the ledger (the newest orders are the unpaid ones)."""
    g.orders = [o for o in g.orders if look.now - o.at < KEPT]
    if not g.orders:
        return 0
    groups = await hq.ledger_groups("kind", "good", since=g.orders[0].at - timedelta(seconds=1))
    paid = sum(x.units for x in groups
               if x.keys["kind"] == "SHIP_PURCHASE" and x.keys["good"] == cfg.freighter_type)
    unpaid = max(0, sum(len(o.systems) for o in g.orders) - paid)
    if running or (look.now - g.orders[-1].at).total_seconds() < cfg.retry_seconds:
        return unpaid
    for order in reversed(g.orders):  # no order runs: what it did not buy it will not
        drop = min(unpaid, len(order.systems))
        order.systems, unpaid = order.systems[:len(order.systems) - drop], unpaid - drop
    g.orders = [o for o in g.orders if o.systems]
    return 0
