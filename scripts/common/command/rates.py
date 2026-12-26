"""What trading earns a ship: measured from the pool's rounds, else the planner's quote."""
from datetime import datetime, timedelta

from scripts.common.api.game import TradeRound
from scripts.common.command.settings import CommandSettings
from scripts.common.earning.settings import EarnSettings

HOUR = 3600.0


def trade_rate(rounds: list[TradeRound], now: datetime, cfg: CommandSettings) -> float | None:
    """
    Net credits per hour per ship from the pool's completed trade rounds (never the ledger's cash: goods bought and
    not yet sold are no loss): each ship's rounds in the window over the time since its first one started, summed over
    the ships. None until the ships have together traded `min_rate_span` seconds.
    """
    since = now - timedelta(seconds=cfg.choice_window)
    done = [r for r in rounds if r.ship and r.finished_at is not None and r.finished_at >= since]
    first: dict[str, datetime] = {}
    for r in done:
        first[r.ship] = max(since, min(r.started_at, first.get(r.ship, r.started_at)))
    seconds = sum((now - at).total_seconds() for at in first.values())
    if seconds < cfg.min_rate_span:
        return None
    return sum(r.actual or 0 for r in done) / seconds * HOUR


def quoted_rate(quote: float, cfg: EarnSettings) -> float:
    """The planner's best route per hour, discounted by `trade_quote_factor` (the best route is the fresh one: it
    wears down as our own trades move the prices) and capped at `trade_quote_cap`."""
    return min(quote * cfg.trade_quote_factor, cfg.trade_quote_cap)
