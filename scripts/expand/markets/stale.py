"""A pool member that sold nothing for `idle_seconds` is released (empty hold only), so `idle.py` can move it; its
system gets no ship in its place for `idle_block_seconds`, but it is never left with no trader at all."""
from datetime import datetime, timedelta

from scripts.common.actions import Action
from scripts.common.api import RemoveMembers
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.progress import ExpandProgress


async def sellers(hq: ExpandHq, now: datetime, seconds: float) -> set[str]:
    """The ships that sold something in the last `seconds`."""
    groups = await hq.ledger_groups("ship", "kind", since=now - timedelta(seconds=seconds))
    return {g.keys["ship"] for g in groups if g.keys["kind"] == "SELL"}


def release_idle(markets: Markets, progress: ExpandProgress, cfg: ExpandConfig, sold: set[str]) -> list[Action]:
    """Also notes since when each member is one (`progress.joined`) and marks the systems that get no ship."""
    now = markets.look.now
    progress.joined = {s: progress.joined.get(s, now) for t in markets.systems.values() for s in t.members}
    progress.dried = {system: at for system, at in progress.dried.items()
                      if (now - at).total_seconds() < cfg.idle_block_seconds}
    empty = {s.symbol for s in markets.look.ships if s.cargo_units == 0}
    actions = []
    for trade in markets.systems.values():
        # no sale by anyone: the ledger or HQ stood still, not these ships
        idle = _idle(trade, progress, cfg, empty - sold, now) if sold and cfg.release_idle else []
        if idle:
            progress.dried[trade.system], trade.released = now, True
            actions.append(_release(trade, idle, cfg))
        trade.dry = trade.system in progress.dried
    return actions


def _idle(trade: SystemTrade, progress: ExpandProgress, cfg: ExpandConfig, unsold: set[str],
          now: datetime) -> list[str]:
    if trade.pool is None:
        return []
    return [s for s in trade.members
            if s in unsold and (now - progress.joined[s]).total_seconds() >= cfg.idle_seconds]


def _release(trade: SystemTrade, ships: list[str], cfg: ExpandConfig) -> Action:
    order = RemoveMembers(operation_id=trade.pool.id, ships=ships, release=True, finish_task=True)
    text = f"{', '.join(ships)} sold nothing for {cfg.idle_seconds / 60:.0f} min: out of the trade pool of"
    return Action(f"pool:{trade.system}", f"{text} {trade.system}", order)
