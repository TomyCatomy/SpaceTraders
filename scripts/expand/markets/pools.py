"""Each system's trade pool: its size from measured rounds, spare ships in, surplus and unpaying ones out."""
from scripts.common.actions import Action, wait
from scripts.common.api import AddMembers, RemoveMembers, StartOperation
from scripts.expand.config import ExpandConfig
from scripts.expand.markets.look import POOL
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.markets.resize import resize
from scripts.expand.progress import ExpandProgress, SystemMarket


def size_pools(markets: Markets, progress: ExpandProgress, cfg: ExpandConfig) -> None:
    for trade in markets.systems.values():
        record = progress.markets.setdefault(trade.system, SystemMarket())
        record.quote = round(trade.quote)
        resize(trade, record, markets, cfg)


def manage(markets: Markets, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    """The sized pools' changes, with the ships `spare` still holds (those jumping elsewhere are not)."""
    return [action for trade in markets.systems.values()
            for action in _move(trade, progress.markets[trade.system], markets, progress, cfg)]


def target(trade: SystemTrade, record: SystemMarket) -> int:
    """The ships the pool should have (resize.py); with no say yet, what it has (a new system: one)."""
    size = record.size
    if size is None:
        size = len(trade.members) or (1 if trade.quote > 0 else 0)
    return min(size, max(len(trade.members), 1)) if trade.dry else size  # one stays: idle ships find no other work


def _move(trade: SystemTrade, record: SystemMarket, markets: Markets, progress: ExpandProgress,
          cfg: ExpandConfig) -> list[Action]:
    wanted, system = target(trade, record), trade.system
    key = f"pool:{system}"
    since = progress.since(key, markets.look.now)
    if trade.released or (since is not None and since < cfg.tick_seconds):
        return []
    if trade.spare and len(trade.members) < wanted:
        return [_join(key, trade, trade.spare[:wanted - len(trade.members)])]
    if trade.pool is not None and len(trade.members) > wanted:
        order = RemoveMembers(operation_id=trade.pool.id, ships=[trade.members[-1]], release=True, finish_task=True)
        why = "no route pays" if not wanted else "it would add too little"
        return [Action(key, f"{trade.members[-1]} leaves the trade pool of {system}: {why}", order)]
    return [] if trade.pool else [wait(key, f"{system}: no trading yet (best route {trade.quote:,.0f}/h)")]


def _join(key: str, trade: SystemTrade, ships: list[str]) -> Action:
    system, names = trade.system, ", ".join(ships)
    if trade.pool is None:
        command = StartOperation(kind="trade", ships={"ship": ships}, labels=["expand", POOL + system])
        return Action(key, f"{names} starts trading in {system} (best route {trade.quote:,.0f}/h)", command)
    return Action(key, f"{names} joins the trade pool of {system}", AddMembers(operation_id=trade.pool.id, ships=ships))
