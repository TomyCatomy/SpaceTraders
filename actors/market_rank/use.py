"""
The learned read targets (pure): `p`, the chance we trade at a market in the next 24 h (a logistic model fitted to
one run's data), and the target `k / sqrt(p)` between a floor and a cap, `k` solved so that the reads wanted a day
come to the budget. Off unless `reads_per_day` is set; `learned_share` of the systems (by a stable hash) use it.
"""
import math
import zlib
from typing import NamedTuple

from actors.market_rank.score import jumps_from
from actors.market_rank.weights import RankWeights
from actors.scout.worth import FUEL_GOODS

REACH = 4  # jumps within which the best price of a good is looked for
NEAR = 100_000  # a good counts as near the best price only if one leg of it is worth this much
CAPS = ((1000, 240.0), (1500, 360.0), (1500, 720.0))  # (markets by p, best first; their longest target in minutes)
LAST_CAP = 1440.0  # every other market is still read daily
CHANGE_PRIOR = 1 / 8  # price changes an hour of a market nothing is known about


class History(NamedTuple):
    """What the model needs of the past, per market."""
    rates: dict[str, float]  # material price changes an hour
    visits48: dict[str, int]  # our trading visits
    visits12: dict[str, int]
    others: dict[str, int]  # other agents' trades in 24 h


def arm(system: str, share: float) -> bool:
    """Whether `system` is in the learned arm: the same for a system every time."""
    return zlib.crc32(system.encode()) % 1000 < share * 1000


def _sides(goods: dict, systems: dict[str, str]) -> tuple[dict, dict]:
    """(good, system) -> the lowest price to buy at, and the highest to sell at."""
    low: dict[tuple[str, str], int] = {}
    high: dict[tuple[str, str], int] = {}
    for market, listed in goods.items():
        for good, listing, price in listed:
            if price is None or good in FUEL_GOODS or market not in systems:
                continue
            key = good, systems[market]
            if listing != "IMPORT":
                low[key] = min(price.purchasePrice, low.get(key, price.purchasePrice))
            if listing != "EXPORT":
                high[key] = max(price.sellPrice, high.get(key, price.sellPrice))
    return low, high


def _near_best(good: str, listing: str, price, near: list[str], low: dict, high: dict) -> bool:
    buy, sell, volume = price
    lo = min((low[good, s] for s in near if (good, s) in low), default=None)
    hi = max((high[good, s] for s in near if (good, s) in high), default=None)
    if lo is None or hi is None:
        return False
    if listing == "EXPORT":
        return hi > buy and buy <= lo * 1.15 and (hi - buy) * min(490, 3 * volume) >= NEAR
    if listing == "IMPORT":
        return sell > lo and sell >= hi * 0.85 and (sell - lo) * min(490, 4 * volume) >= NEAR
    return False


def best_goods(goods: dict, systems: dict[str, str], links: dict, unbuilt: set[str]) -> dict[str, int]:
    """Market -> its goods near the best price in reach."""
    low, high = _sides(goods, systems)
    near: dict[str, list[str]] = {}
    found = {}
    for market, system in systems.items():
        if system not in near:
            near[system] = [s for s, jumps in jumps_from([system], links, unbuilt).items() if jumps <= REACH]
        found[market] = sum(_near_best(good, listing, price, near[system], low, high)
                            for good, listing, price in goods.get(market, ())
                            if price is not None and good not in FUEL_GOODS)
    return found


def chance(base: float, rate: float, visits48: int, best: int, others: int, visits12: int) -> float:
    z = (-3.71 + 1.16 * math.log1p(base / 1e4) + 0.59 * math.log(rate) + 0.29 * math.log1p(visits48)
         + 0.24 * math.log1p(best) + 0.15 * math.log1p(others) + 0.13 * math.log1p(visits12))
    return 1 / (1 + math.exp(-z))


def chances(goods: dict, systems: dict[str, str], links: dict, unbuilt: set[str], base: dict[str, float],
            past: History) -> dict[str, float]:
    best = best_goods(goods, systems, links, unbuilt)
    return {m: chance(base.get(m, 0.0), past.rates.get(m, CHANGE_PRIOR), past.visits48.get(m, 0), best[m],
                      past.others.get(m, 0), past.visits12.get(m, 0)) for m in systems}


def _caps(p: dict[str, float]) -> dict[str, float]:
    order = sorted(p, key=lambda m: (-p[m], m))
    found, start = dict.fromkeys(order, LAST_CAP), 0
    for count, cap in CAPS:
        found.update(dict.fromkeys(order[start:start + count], cap))
        start += count
    return found


def targets(p: dict[str, float], systems: dict[str, str], listed: list[str], w: RankWeights) -> dict[str, float]:
    """Market -> read target (minutes) for the `listed` markets (those read and worth reading) of the learned arm,
    which gets its share, by markets, of `reads_per_day`. Empty when off."""
    chosen = [m for m in listed if m in p and arm(systems[m], w.learned_share)]
    if w.reads_per_day <= 0 or not chosen:
        return {}
    budget = w.reads_per_day * len(chosen) / len(listed)
    caps = _caps({m: p[m] for m in listed if m in p})
    shape = [(m, 1 / math.sqrt(max(p[m], 1e-6)), caps[m]) for m in chosen]

    def at(k: float) -> dict[str, float]:
        return {m: max(w.learned_floor, min(k * s, cap)) for m, s, cap in shape}

    low, high = 1e-3, 1e5
    for _ in range(40):
        mid = math.sqrt(low * high)
        wanted = sum(1440 / t for t in at(mid).values())
        low, high = (mid, high) if wanted > budget else (low, mid)
    return at(high)
