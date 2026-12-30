"""Rule 2: a small trader ("shuttle") is bought only until the first freighter, when no trader is idle (and another
would not be either: `acquire._buys`), under the request limit, at most one an hour."""
import logging
from datetime import timedelta

from scripts.common.api import HqUnavailable
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.markets.look_types import Markets
from scripts.expand.progress import ExpandProgress

log = logging.getLogger("expand")


async def may_buy_shuttle(hq: ExpandHq, markets: Markets, progress: ExpandProgress, cfg: ExpandConfig) -> bool:
    if not cfg.buy_traders or progress.growth.freighter_at is not None:
        return False
    if progress.idle_traders or any(t.spare for t in markets.systems.values()):
        return False
    if await bought_lately(hq, markets, cfg):
        return False
    try:
        return await hq.request_share(cfg.request_window) < cfg.request_limit
    except HqUnavailable as error:  # an HQ that records no requests: whether there is room is not known
        log.warning("the request share is not known: %s", error)
        return False


async def bought_lately(hq: ExpandHq, markets: Markets, cfg: ExpandConfig) -> bool:
    since = markets.look.now - timedelta(seconds=cfg.shuttle_interval)
    groups = await hq.ledger_groups("kind", "good", since=since)
    return any(x.keys["kind"] == "SHIP_PURCHASE" and x.keys["good"] == cfg.trader_type and x.units for x in groups)
