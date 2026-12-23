"""Frozen-market detection (pure over HQ's summaries of the price history and ledger): observes only, changes no
behavior."""
from dataclasses import dataclass
from typing import Any

from scripts.startup.config import StartupConfig


@dataclass(frozen=True)
class Freeze:
    """How many of the markets we did not trade (and have enough reads of) showed no change over their last reads."""
    checked: int = 0
    stale: int = 0
    share_needed: float = 0.8

    @property
    def share(self) -> float:
        return self.stale / self.checked if self.checked else 0.0

    @property
    def frozen(self) -> bool:
        return self.checked > 0 and self.share >= self.share_needed

    def text(self) -> str:
        return f"{self.stale}/{self.checked} untraded markets unchanged (need {self.share_needed:.0%})"


def observe_freeze(snap: Any, cfg: StartupConfig) -> Freeze:
    """Judge the home system's markets over the lookback."""
    return judge(snap.market_reads, snap.traded, cfg)


def lookback_minutes(cfg: StartupConfig) -> float:
    """How far back reads count: enough to hold `freeze_reads` reads spread over `freeze_min_minutes`, with slack."""
    return max(4 * cfg.freeze_min_minutes, 360.0)


def judge(markets: list, traded: set[str | None], cfg: StartupConfig) -> Freeze:
    """Markets with enough reads that we did not trade, and how many of them did not change. Enough: at least
    `freeze_reads` reads, the last of them spanning `freeze_min_minutes` (`markets`: HQ's `/price-history/reads`)."""
    enough = [m for m in markets if m.market not in traded and m.reads >= cfg.freeze_reads
              and m.span_seconds >= cfg.freeze_min_minutes * 60]
    return Freeze(len(enough), sum(m.unchanged for m in enough), cfg.freeze_share)
