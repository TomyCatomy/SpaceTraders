"""The score of each market read, and the jumps to the nearest trading ship (pure)."""
from collections.abc import Iterable
from datetime import datetime
from typing import NamedTuple

from actors.market_rank.frequent import boost
from actors.market_rank.weights import RankWeights
from actors.scout.tiers import Tiers


class Market(NamedTuple):
    symbol: str
    system: str
    read_at: datetime | None  # None: never read (or its shipyard's ship prices)
    idle: bool  # read once, fuel goods only: never again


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


STOPPED = 1e8  # a refresh-tier target this large says not to read again (scripts/expand/tiers/, near the reset)


def scores(markets: Iterable[Market], weight: dict[str, float], jumps: dict[str, int], tiers: Tiers | None,
           now: datetime, w: RankWeights, visits: dict[str, int] | None = None) -> dict[str, float]:
    """Market -> its score; idle and just-read markets have none, nor those the tiers have stopped."""
    found = {}
    for m in markets:
        age = w.never_age if m.read_at is None else (now - m.read_at).total_seconds() / 60
        stopped = tiers is not None and tiers.ages.get(m.symbol, tiers.default) >= STOPPED
        if m.idle or age < w.min_age or (stopped and m.read_at is not None):
            continue
        away = jumps.get(m.system, w.unreachable)
        value = weight.get(m.symbol, w.weight_floor)
        if m.read_at is None:
            value = max(value, w.never_weight)
        score = value * age / (1 + away / w.jump_half)
        found[m.symbol] = score * boost((visits or {}).get(m.symbol, 0), w)
    return found
