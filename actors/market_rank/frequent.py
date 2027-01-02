"""
The boost of the markets our trading ships trade at (pure): a factor on the read score, never below 1.

    factor = 1 + frequent_boost x min(1, visits / frequent_visits)

A visit is one ship's trading at one market: its transactions there less than `frequent_gap` minutes apart, however
many batches they are. Visits are those of the last `frequent_hours`.
"""
from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timedelta

from actors.market_rank.weights import RankWeights


def visits(trades: Iterable[tuple[str, str, datetime]], w: RankWeights) -> dict[str, int]:
    """Market -> the visits in `trades`, (ship, market, when) in any order."""
    gap, last, found = timedelta(minutes=w.frequent_gap), {}, Counter()
    for ship, market, at in sorted(trades, key=lambda t: t[2]):
        before = last.get((ship, market))
        found[market] += before is None or at - before > gap
        last[ship, market] = at
    return dict(found)


def boost(count: int, w: RankWeights) -> float:
    return 1 + w.frequent_boost * min(1.0, count / w.frequent_visits)
