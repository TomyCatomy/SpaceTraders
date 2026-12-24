"""Each system's trade pool: its size from measured rounds, spare ships in, surplus and unpaying ones out."""
from scripts.common.actions import Action, wait
from scripts.common.api import AddMembers, RemoveMembers, StartOperation
from scripts.expand.config import ExpandConfig
from scripts.expand.markets.look import POOL, Markets, SystemTrade
from scripts.expand.progress import ExpandProgress, SystemMarket


def manage(markets: Markets, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    actions = []
    for trade in markets.systems.values():
        record = progress.markets.setdefault(trade.system, SystemMarket())
        record.quote = round(trade.quote)
        _size(trade, record, markets, cfg)
        actions += _move(trade, record, markets, progress, cfg)
    return actions


def target(trade: SystemTrade, record: SystemMarket) -> int:
    """The ships the pool should have: as measured; before that, what it has (a new system: one)."""
    if record.size is not None:
        return record.size
    return len(trade.members) or (1 if trade.quote > 0 else 0)


def _size(trade: SystemTrade, record: SystemMarket, markets: Markets, cfg: ExpandConfig) -> None:
    now, ships = markets.look.now, len(trade.members)
    record.measured = record.measured or trade.sizing is not None
    record.dry_since = None if trade.quote > 0 or trade.sizing else record.dry_since or now
    if trade.pool is None:
        record.size = None
        return
    if record.sized_at is None and not ships:
        return  # only the command ship in it: nothing to size yet
    if record.sized_at is None:
        record.size, record.sized_at = ships, now
    dry = record.dry_since is not None and (now - record.dry_since).total_seconds() >= cfg.size_window
    if dry and trade.system != markets.look.system:
        record.size = 0
    elif trade.sizing and (now - record.sized_at).total_seconds() >= cfg.size_interval:
        step = 1 if trade.sizing.grow > ships else -1 if trade.sizing.keep < ships else 0
        record.size, record.sized_at = max(1, ships + step), now


def _move(trade: SystemTrade, record: SystemMarket, markets: Markets, progress: ExpandProgress,
          cfg: ExpandConfig) -> list[Action]:
    wanted, system = target(trade, record), trade.system
    key = f"pool:{system}"
    since = progress.since(key, markets.look.now)
    if since is not None and since < cfg.tick_seconds:
        return []
    if trade.spare and len(trade.members) < wanted:
        ship = trade.spare[0]
        if trade.pool is None:
            command = StartOperation(kind="trade", ships={"ship": [ship]}, labels=["expand", POOL + system])
            return [Action(key, f"{ship} starts trading in {system} (best route {trade.quote:,.0f}/h)", command)]
        return [Action(key, f"{ship} joins the trade pool of {system}", AddMembers(operation_id=trade.pool.id,
                                                                                 ships=[ship]))]
    if trade.pool is not None and len(trade.members) > wanted:
        order = RemoveMembers(operation_id=trade.pool.id, ships=[trade.members[-1]], release=True, finish_task=True)
        why = "no route pays" if not wanted else "it would add too little"
        return [Action(key, f"{trade.members[-1]} leaves the trade pool of {system}: {why}", order)]
    return [] if trade.pool else [wait(key, f"{system}: no trading yet (best route {trade.quote:,.0f}/h)")]
