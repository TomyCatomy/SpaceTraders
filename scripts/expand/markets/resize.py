"""A pool's size: what the current prices pay (depth.py, corrected by what its rounds made of their plans) and what
its completed rounds pay (common/earning/sizing.py). It grows at once; a ship is let go only after the pool has had
too many by both for `shrink_seconds`, so one reading moves nothing back."""
from scripts.common.earning import floor_rate
from scripts.expand.config import ExpandConfig
from scripts.expand.markets.depth import paying
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.progress import SystemMarket

FACTOR = (0.3, 1.2)


def resize(trade: SystemTrade, record: SystemMarket, markets: Markets, cfg: ExpandConfig) -> None:
    now, ships = markets.look.now, len(trade.members) + trade.coming
    _correct(trade, record, now, cfg)
    record.dry_since = None if trade.quote > 0 or trade.sizing else record.dry_since or now
    grow = paying(trade.values, floor_rate(cfg) * (1 + cfg.size_band))
    if trade.pool is None:
        record.size, record.surplus_since = grow or None, None
        return
    keep = paying(trade.values, floor_rate(cfg) * (1 - cfg.size_band))
    grow, keep = _measured(trade, record, ships, grow, keep, now, cfg)
    dry = record.dry_since is not None and (now - record.dry_since).total_seconds() >= cfg.size_window
    if dry and trade.system != markets.look.system:
        record.size = 0
        return
    size = max(ships, min(record.size or 0, grow), grow)  # ships still wanted but not there are dropped at once
    size = max(size, min(record.size or 0, max(keep, 1)))
    record.size = _shrunk(size, max(keep, 1), record, now, cfg)


def _measured(trade, record, ships, grow, keep, now, cfg) -> tuple[int, int]:
    """Its rounds keep the ships that pay, and ask for one more every `size_interval` while they all pay well."""
    if trade.sizing is None:
        return grow, keep
    due = record.sized_at is None or (now - record.sized_at).total_seconds() >= cfg.size_interval
    if due and trade.sizing.grow > ships:
        grow, record.sized_at = max(grow, ships + 1), now
    return grow, max(keep, trade.sizing.keep)


def _shrunk(size: int, keep: int, record: SystemMarket, now, cfg: ExpandConfig) -> int:
    if size <= keep:
        record.surplus_since = None
        return size
    record.surplus_since = record.surplus_since or now
    if (now - record.surplus_since).total_seconds() < cfg.shrink_seconds:
        return size
    record.surplus_since = now
    return size - 1


def _correct(trade: SystemTrade, record: SystemMarket, now, cfg: ExpandConfig) -> None:
    """Move `factor` towards the measured ratio, once a `size_interval`."""
    if trade.ratio is None:
        return
    if record.factor_at and (now - record.factor_at).total_seconds() < cfg.size_interval:
        return
    low, high = FACTOR
    record.factor = min(high, max(low, 0.7 * record.factor + 0.3 * trade.ratio))
    record.factor_at = now
