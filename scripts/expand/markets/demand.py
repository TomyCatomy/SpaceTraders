"""What the claim pause is judged by (`../claims.py`): the idle small traders and the systems waiting for a ship."""
from scripts.common.haul import haulable
from scripts.expand.config import ExpandConfig
from scripts.expand.markets.look import haulers
from scripts.expand.markets.look_types import Markets
from scripts.expand.progress import ExpandProgress


def note_demand(markets: Markets, progress: ExpandProgress, cfg: ExpandConfig, sold: set[str]) -> None:
    """Record the idle small traders (no sale lately, not held) and the backlog: read systems with a route of
    `claim_backlog_rate` and no ship there or coming."""
    look, haul = markets.look, cfg.haul_settings()
    apart = sold | look.held | set(progress.growth.selling)  # sold lately, held, or being sold for good
    progress.idle_traders = sum(
        s.symbol not in apart and not haulable(s.symbol, s.role, s.cargo_capacity, haul)
        for s in haulers(look, cfg))
    read = {name for name, found in progress.systems.items() if found.read}
    waiting = [t for t in markets.systems.values() if t.system in read and t.quote >= cfg.claim_backlog_rate
               and not (t.members or t.spare or t.coming or t.dry)]
    progress.waiting = [t.system for t in sorted(waiting, key=lambda t: (-t.quote, t.system))]
    progress.backlog = len(waiting)
