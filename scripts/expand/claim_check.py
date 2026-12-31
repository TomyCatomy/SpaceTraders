"""Once an hour: what completed trades made in the last `claim_window`, against the best such window of the run, which
decides the claims (`claims.py`). Trades of the pools come from HQ's trade log (`GET /trades`), the freighters' hauls
from the hauling record; the log leaves a haul's purchases out, so nothing counts twice."""
import logging
from datetime import datetime, timedelta
from pathlib import Path

from scripts.common.haul import load_record
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress

log = logging.getLogger("expand")


class _Profits:
    """The profit of the completed trades and hauls between two times."""

    def __init__(self, hq: ExpandHq, hauls: list, now: datetime):
        self.hq, self.hauls, self.now = hq, hauls, now
        self.nets: dict[datetime, int] = {now: 0}  # since -> HQ's net of the trades completed from then on

    async def _net(self, since: datetime) -> int:
        if since not in self.nets:
            self.nets[since] = await self.hq.trade_net(since)
        return self.nets[since]

    async def between(self, since: datetime, until: datetime) -> int:
        hauled = sum(h.actual for h in self.hauls if since < h.finished_at <= until)
        return await self._net(since) - await self._net(until) + hauled


async def _best_before(hq: ExpandHq, profits: _Profits, cfg: ExpandConfig) -> int | None:
    """The best window ending a whole number of intervals ago, back to the run's first sale (None: none yet)."""
    sales = [g.first_at for g in await hq.ledger_groups("kind") if g.keys["kind"] == "SELL"]
    if not sales:
        return None
    window = timedelta(seconds=cfg.claim_window)
    step = timedelta(seconds=max(60.0, cfg.claim_interval))  # tiers.json may hold anything: the walk must end
    end, best = profits.now - step, None
    while end > min(sales):
        found = await profits.between(end - window, end)
        best, end = found if best is None else max(best, found), end - step
    return best


async def check_claims(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig, haul: Path) -> None:
    """Every `claim_interval`; the verdict holds until the next. The first one seeds the peak from the history."""
    check = progress.claim_check
    if check.at is not None and (look.now - check.at).total_seconds() < cfg.claim_interval:
        return
    profits = _Profits(hq, load_record(haul, look.now).hauls, look.now)
    profit = await profits.between(look.now - timedelta(seconds=cfg.claim_window), look.now)
    peak = check.peak if check.at is not None else await _best_before(hq, profits, cfg)
    check.peak = profit if peak is None else max(peak, profit)
    check.at, check.profit = look.now, profit
    check.claim = check.peak > 0 and profit <= (1 - cfg.claim_drop) * check.peak
    _say(progress, cfg)


def _say(progress: ExpandProgress, cfg: ExpandConfig) -> None:
    check = progress.claim_check
    verdict = "claim new systems" if check.claim else "no new claims"
    if progress.growth.freighter_at is None:
        verdict = f"claim new systems until the first freighter (else: {verdict})"
    log.info("claims: the last %.1f h made %s, the best such window %s: %s", cfg.claim_window / 3600,
             f"{check.profit:,}", f"{check.peak:,}", verdict)
