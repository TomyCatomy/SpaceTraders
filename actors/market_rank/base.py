"""
The base score of a market (pure, no age, no distance): what one transaction of each good it trades could earn with
the best other side within `reach` jumps (margin times the smaller trade volume), from last known prices. Fuel goods
never count.
"""
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable

from actors.market_rank.score import jumps_from
from actors.market_rank.weights import RankWeights
from actors.scout.worth import FUEL_GOODS

Goods = dict[str, list[tuple[str, str, object]]]  # market -> (good, listing, price or None)


def _sides(goods: Goods, systems: dict[str, str]) -> tuple[dict, dict]:
    """(good, system) -> the cheapest source and the best-paying sink there, as (price, volume)."""
    sources: dict[tuple[str, str], tuple[int, int]] = {}
    sinks: dict[tuple[str, str], tuple[int, int]] = {}
    for market, listed in goods.items():
        for good, listing, price in listed:
            if price is None or good in FUEL_GOODS or market not in systems:
                continue
            key = good, systems[market]
            if listing != "IMPORT" and (key not in sources or price.purchasePrice < sources[key][0]):
                sources[key] = price.purchasePrice, price.tradeVolume
            if listing != "EXPORT" and (key not in sinks or price.sellPrice > sinks[key][0]):
                sinks[key] = price.sellPrice, price.tradeVolume
    return sources, sinks


def _worth(listing: str, price, good: str, near: Iterable[str], sources: dict, sinks: dict) -> int:
    best = 0
    for system in near:
        if listing != "IMPORT" and (sink := sinks.get((good, system))):  # we buy here and sell there
            best = max(best, (sink[0] - price.purchasePrice) * min(price.tradeVolume, sink[1]))
        if listing != "EXPORT" and (source := sources.get((good, system))):  # we buy there and sell here
            best = max(best, (price.sellPrice - source[0]) * min(price.tradeVolume, source[1]))
    return best


def base_scores(goods: Goods, systems: dict[str, str], links: dict[str, list[str]], unbuilt: set[str],
                reach: int) -> dict[str, float]:
    """Market -> its base score (0: nothing priced, or nothing that pairs at a profit)."""
    sources, sinks = _sides(goods, systems)
    near: dict[str, list[str]] = {}
    found: dict[str, float] = defaultdict(float)
    for market, system in systems.items():
        if system not in near:
            near[system] = [s for s, jumps in jumps_from([system], links, unbuilt).items() if jumps <= reach]
        for good, listing, price in goods.get(market, ()):
            if price is not None and good not in FUEL_GOODS:
                found[market] += _worth(listing, price, good, near[system], sources, sinks)
    return {market: found.get(market, 0.0) for market in systems}


def curve(rank: float, w: RankWeights) -> float:
    """The weight at `rank` (0 .. 1, the share of markets below): `weight_floor` at 0, `weight_mid` at
    `weight_mid_rank`, 1 at the top, exponential in between."""
    if rank <= w.weight_mid_rank:
        return w.weight_floor * (w.weight_mid / w.weight_floor) ** (rank / w.weight_mid_rank)
    return w.weight_mid ** ((1 - rank) / (1 - w.weight_mid_rank))


def weights_of(base: dict[str, float], w: RankWeights) -> dict[str, float]:
    """Market -> its queueing weight by the rank of its base score among the markets something can be earned at (equal
    scores, equal weights); the others (0) are not ranked and have the floor."""
    order = sorted(v for v in base.values() if v > 0)
    def rank(value: float) -> float:
        return 1.0 if value == order[-1] else bisect_left(order, value) / bisect_left(order, order[-1])

    return {m: curve(rank(v), w) if v > 0 else w.weight_floor for m, v in base.items()}
