"""The running extraction's transports, by measured value (common/earning/transports.py): a spare hauler of its system
joins while hauling beats trading, one leaves while trading is short and pays more. Held ships are never spare, and
none is bought. The home pool's size takes what one more transport would add as its floor (`worth`)."""
from dataclasses import dataclass
from datetime import timedelta

from scripts.common.actions import Action
from scripts.common.api import AddMembers, RunningActor
from scripts.common.earning.haul import Haul, measure
from scripts.common.earning.transports import Change, follow_worth, short_unmeasured
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.markets.pools import target
from scripts.expand.progress import ExpandProgress

KEY = "transports"


@dataclass
class Extraction:
    op: RunningActor | None = None  # the running one
    haul: Haul | None = None  # what its transports are worth (None: not measured yet)

    @property
    def system(self) -> str | None:
        return self.op.sites[0].waypoint.rsplit("-", 1)[0] if self.op and self.op.sites else None

    def worth(self) -> dict[str, float]:
        """system -> what one more transport there would add per hour."""
        return {} if self.haul is None or self.system is None else {self.system: self.haul.add()}


async def look_extraction(hq: ExpandHq, look: Look, cfg: ExpandConfig) -> Extraction:
    actors = (await hq.observation()).actors
    op = next((a for a in actors if a.kind == "extraction" and not a.stopping and not a.paused), None)
    if op is None:
        return Extraction()
    entries = await hq.ledger(actor_kind="extraction", since=look.now - timedelta(seconds=cfg.size_window))
    ships = {s.symbol: s for s in look.ships}
    return Extraction(op, measure(entries, op, ships, look.now, cfg, cfg.trader_cargo))


def transports(extraction: Extraction, markets: Markets, progress: ExpandProgress,
               cfg: ExpandConfig) -> list[Action]:
    """After the pools took their ships: at most one change. A ship taken here is no longer spare for the rest."""
    op, trade = extraction.op, markets.systems.get(extraction.system)
    if op is None or trade is None:
        return []
    ships = {s.symbol: s for s in markets.look.ships}
    waiting = len(trade.members) < target(trade, progress.markets[trade.system])
    spare = [] if waiting else [s for s in trade.spare if ships[s].cargo_units == 0]
    since = progress.since(KEY, markets.look.now)
    if extraction.haul is None:
        change = _lend(op, spare, since, cfg)
    else:
        change = follow_worth(extraction.haul, op, ships, spare, _trading(trade),
                              waiting and not trade.spare, cfg, since)
    if change is None:
        return []
    trade.spare = [s for s in trade.spare if s not in change[1].ships]
    return [Action(KEY, *change)]


def _trading(trade: SystemTrade) -> float | None:
    """What one more ship would make in the system's pool (None: the pool's size is not judged yet)."""
    if trade.pool is None:
        return 0.0
    return None if trade.sizing is None else trade.sizing.marginal(len(trade.members))


def _lend(op: RunningActor, spare: list[str], since: float | None, cfg: ExpandConfig) -> Change | None:
    """Not measured yet: an idle ship, if the extraction's own sizing asks for it."""
    extractors = sum(len(site.extractors) for site in op.sites)
    if not spare or extractors < 2 or not short_unmeasured(None, op):
        return None
    if since is not None and since < cfg.retry_seconds:
        return None
    order = AddMembers(operation_id=op.actor_id, role="transport", ships=spare[:1])
    return f"{spare[0]} joins the extraction as a transport: its sizing asks for more", order
