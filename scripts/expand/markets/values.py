"""What each further ship of a system would add. HQ takes 20-50 s of CPU to list one system's routes, so a tick reads
`route_reads` of them (never read first, best quote first, then the oldest) and keeps what they pay; a system not read
yet is estimated from its quote, so no idle ship waits for the reads."""
import logging
from datetime import datetime

from scripts.common.api import HqUnavailable
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.markets.depth import discounted, ship_values
from scripts.expand.markets.look_types import SystemTrade
from scripts.expand.progress import ExpandProgress, SystemMarket

log = logging.getLogger("expand")


async def set_values(hq: ExpandHq, systems: dict[str, SystemTrade], progress: ExpandProgress, now: datetime,
                     cfg: ExpandConfig, spec: tuple[int, int, int]) -> None:
    """`spec`: the quoted ship's speed, hold and tank."""
    paying = [(s, progress.markets.setdefault(s.system, SystemMarket())) for s in systems.values() if s.quote]
    for trade, record in _due(paying, now, cfg):
        await _read(hq, trade.system, record, now, cfg, spec)
    for trade, record in paying:
        trade.values = _estimate(trade, cfg) if record.valued_at is None else record.values


def _due(paying: list, now: datetime, cfg: ExpandConfig) -> list:
    old = [(t, r) for t, r in paying if r.valued_at is None or (now - r.valued_at).total_seconds() >= cfg.route_age]
    old.sort(key=lambda i: (i[1].valued_at is not None, i[1].valued_at or now, -i[0].quote))
    return old[:cfg.route_reads]


async def _read(hq: ExpandHq, system: str, record: SystemMarket, now: datetime, cfg: ExpandConfig,
                spec: tuple[int, int, int]) -> None:
    try:
        routes = await hq.intra_routes(system, *spec, cfg.price_age)
    except HqUnavailable as error:
        log.warning("the routes of %s were not read: %s", system, error)
        return
    record.values, record.valued_at = ship_values(routes, record.factor, cfg), now


def _estimate(trade: SystemTrade, cfg: ExpandConfig) -> tuple[float, ...]:
    """The quote, discounted, for the ships the pool has (an empty system: one)."""
    return (discounted(trade.quote, cfg),) * max(1, len(trade.members))
