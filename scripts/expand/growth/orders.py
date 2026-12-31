"""Which freighter orders are still unpaid; the ones that ended without buying are forgotten: at once, with why, when
HQ shows how the order ended, else after `retry_seconds` with no order running."""
from datetime import timedelta

from scripts.expand.config import ExpandConfig
from scripts.expand.growth_record import Growth, Order
from scripts.expand.hq import EndedOrder, ExpandHq
from scripts.expand.look import Look

KEPT = timedelta(hours=2)
ENDED = ("DONE", "FAILED", "CANCELLED")


async def settle_orders(hq: ExpandHq, look: Look, g: Growth, cfg: ExpandConfig,
                        running: bool) -> tuple[int, list[str]]:
    """Ships ordered and not bought yet, by the ledger (the newest orders are the unpaid ones), and why orders that
    just ended bought nothing."""
    g.orders = [o for o in g.orders if look.now - o.at < KEPT]
    failed = [] if running or not g.orders else await _forget_ended(hq, g, cfg)
    if not g.orders:
        return 0, failed
    groups = await hq.ledger_groups("kind", "good", since=g.orders[0].at - timedelta(seconds=1))
    paid = sum(x.units for x in groups
               if x.keys["kind"] == "SHIP_PURCHASE" and x.keys["good"] == cfg.freighter_type)
    unpaid = max(0, sum(len(o.systems) for o in g.orders) - paid)
    if running or (look.now - g.orders[-1].at).total_seconds() < cfg.retry_seconds:
        return unpaid, failed
    for order in reversed(g.orders):  # no order runs: what it did not buy it will not
        drop = min(unpaid, len(order.systems))
        order.systems, unpaid = order.systems[:len(order.systems) - drop], unpaid - drop
    g.orders = [o for o in g.orders if o.systems]
    return 0, failed


async def _forget_ended(hq: ExpandHq, g: Growth, cfg: ExpandConfig) -> list[str]:
    """Cut each ended order to what it bought: it counts no longer against the pace or the savings."""
    ended = {o.actor_id: o for o in await hq.ship_orders() if o.status in ENDED}
    why = [_cut(order, ended[order.actor_id], cfg) for order in g.orders if order.actor_id in ended]
    g.orders = [o for o in g.orders if o.systems]
    return list(dict.fromkeys(w for w in why if w))


def _cut(order: Order, end: EndedOrder, cfg: ExpandConfig) -> str | None:
    bought = sum(b.get("ship_type") == cfg.freighter_type for b in end.bought)
    if bought >= len(order.systems):
        return None
    order.systems = order.systems[:bought]
    return end.skipped.get(cfg.freighter_type) or end.last_error or f"the order ended {end.status}"
