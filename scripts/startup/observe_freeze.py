"""Frozen-market detection (pure over cached `price_history` and the ledger): observes only, changes no behavior."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from scripts.startup.config import StartupConfig

Signature = tuple  # one read's (good, prices, supply, activity) rows, sorted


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


def observe_freeze(obs: Any, reader: Any, cfg: StartupConfig) -> Freeze:
    """Read the history of the home system's markets since the lookback and judge it."""
    since = obs.now - timedelta(minutes=lookback_minutes(cfg))
    points = reader.price_history(system=obs.system, since=since, limit=None)
    traded = {e.waypoint for e in reader.ledger(since=since, limit=None) if e.kind in ("PURCHASE", "SELL")}
    return judge(points, traded, cfg)


def lookback_minutes(cfg: StartupConfig) -> float:
    """How far back reads count: enough to hold `freeze_reads` reads spread over `freeze_min_minutes`, with slack."""
    return max(4 * cfg.freeze_min_minutes, 360.0)


def judge(points: list, traded: set[str | None], cfg: StartupConfig) -> Freeze:
    """Markets with enough reads that we did not trade, and how many of them did not change."""
    reads = reads_by_market(points)
    checked = stale = 0
    for market, series in reads.items():
        if market in traded or not _enough(series, cfg):
            continue
        checked += 1
        stale += _unchanged(series[-cfg.freeze_reads:])
    return Freeze(checked, stale, cfg.freeze_share)


def reads_by_market(points: list) -> dict[str, list[tuple[datetime, Signature]]]:
    """Per market its reads (the points sharing a read time), oldest first, each as a comparable signature."""
    grouped: dict[str, dict[datetime, list]] = defaultdict(lambda: defaultdict(list))
    for p in points:
        grouped[p.market][p.at].append((p.good, p.purchase_price, p.sell_price, p.supply, p.activity))
    return {m: [(at, tuple(sorted(rows, key=lambda r: r[0]))) for at, rows in sorted(by_at.items())]
            for m, by_at in grouped.items()}


def _enough(series: list, cfg: StartupConfig) -> bool:
    """At least `freeze_reads` reads, the last of them spanning `freeze_min_minutes`."""
    last = series[-cfg.freeze_reads:]
    return len(last) >= cfg.freeze_reads and (last[-1][0] - last[0][0]).total_seconds() >= cfg.freeze_min_minutes * 60


def _unchanged(last: list) -> bool:
    return all(signature == last[0][1] for _, signature in last)
