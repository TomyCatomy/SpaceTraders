"""The score of each market read, and the jumps to the nearest trading ship (pure)."""
from collections.abc import Iterable
from datetime import datetime
from statistics import median_low
from typing import NamedTuple

from actors.market_rank.base_curve import curve
from actors.market_rank.frequent import boost
from actors.market_rank.weights import RankWeights
from actors.scout.tiers import Tiers


class Market(NamedTuple):
    symbol: str
    system: str
    read_at: datetime | None  # None: never read (or its shipyard's ship prices)
    idle: bool  # read once, nothing but FUEL: never again


def jumps_from(starts: Iterable[str], links: dict[str, list[str]], unbuilt: set[str]) -> dict[str, int]:
    """System -> jumps from the nearest of `starts`, through built gates only."""
    found = dict.fromkeys(starts, 0)
    frontier, jumps = list(found), 0
    while frontier:
        jumps += 1
        there = [t for here in frontier if here not in unbuilt for t in links.get(here, ())
                 if t not in found and t not in unbuilt]
        frontier = list(dict.fromkeys(there))
        found.update(dict.fromkeys(frontier, jumps))
    return found


NEVER = 1e4  # the smart score of a market never read: before all others
JUST_READ = 5.0  # minutes: a smart read again sooner is wasted
LEAST = 0.01  # the smart priority of a market with none
STOPPED = 1e8  # a refresh-tier target this large says not to read again (scripts/expand/tiers/, near the reset)


def _discount(jumps: int, w: RankWeights) -> float:
    return 1 + jumps / w.jump_half


def scores(markets: Iterable[Market], weight: dict[str, float], jumps: dict[str, int], tiers: Tiers | None,
           now: datetime, w: RankWeights, visits: dict[str, int] | None = None,
           smart: dict[str, float] | None = None) -> dict[str, float]:
    """Market -> its score, age over read target, for the reads that are due (1 or more); idle markets have none,
    nor those the tiers have stopped. The target is `best_interval / weight`, longer farther from the trading ships
    than the typical (median) read market is, shorter nearer and for a much used one, never under `best_interval`.
    With `smart` (use.py, market -> priority) every read market has a score instead, hours unread x priority."""
    listed = [m for m in markets if not m.idle]
    away = {m.system: jumps.get(m.system, w.unreachable) for m in listed}
    typical = _discount(median_low([away[m.system] for m in listed if m.read_at is not None] or [0]), w)
    least, found = curve(0.0, w), {}
    for m in listed:
        age = w.never_age if m.read_at is None else (now - m.read_at).total_seconds() / 60
        stopped = tiers is not None and tiers.ages.get(m.symbol, tiers.default) >= STOPPED
        if stopped and m.read_at is not None:
            continue
        if smart is not None:
            if m.read_at is None:
                found[m.symbol] = NEVER
            elif age >= JUST_READ:
                found[m.symbol] = age / 60 * smart.get(m.symbol, LEAST)
            continue
        target = w.best_interval  # never read: due at once, and first
        if m.read_at is not None:
            slower = _discount(away[m.system], w) / typical / boost((visits or {}).get(m.symbol, 0), w)
            target = max(target, w.best_interval / weight.get(m.symbol, least) * slower)
        if age >= target:
            found[m.symbol] = age / target
    return found
