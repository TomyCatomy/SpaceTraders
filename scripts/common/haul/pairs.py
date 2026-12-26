"""The (buy market, sell market) pairs worth pricing, and the goods each can carry."""
from collections.abc import Callable
from itertools import islice

from scripts.common.haul.config import HaulConfig
from scripts.common.haul.model import Quote, system_of
from scripts.common.haul.universe import Universe

PER_GOOD = 25  # cheapest sources and dearest buyers of each good looked at

Pairs = list[tuple[tuple[str, str], list[tuple[Quote, Quote]]]]


def by_good(universe: Universe, since: float, listings: tuple[str, ...]) -> dict[str, list[Quote]]:
    found: dict[str, list[Quote]] = {}
    for goods in universe.quotes.values():
        for q in goods.values():
            if q.at >= since and q.listing in listings and q.good != "FUEL" and q.volume > 0:
                found.setdefault(q.good, []).append(q)
    return found


def free(quotes: list[Quote], side: str, claimed: frozenset) -> list[Quote]:
    """`quotes` whose good is not claimed on `side` in their system."""
    return [q for q in quotes if (system_of(q.market), q.good, side) not in claimed]


def pairs(buys: dict[str, list[Quote]], sales: dict[str, list[Quote]], cfg: HaulConfig, start: str,
          reaches: Callable[[str, str], bool], capacity: int, claimed: frozenset = frozenset()) -> Pairs:
    """Every pair a ship at `start` can fly, unclaimed goods only, best first by a rough bound on what a hold of
    `capacity` could earn there. Reach is checked before the cheapest and dearest are taken: taken from the whole
    universe, they are soon all out of reach."""
    goods: dict[tuple[str, str], list[tuple[Quote, Quote]]] = {}
    bound: dict[tuple[str, str], float] = {}
    for good, offers in buys.items():
        near = [q for q in free(offers, "B", claimed) if reaches(start, q.market)]
        dear = sorted(free(sales.get(good, []), "S", claimed), key=lambda q: -q.sell)
        for b in sorted(near, key=lambda q: q.buy)[:PER_GOOD]:
            for s in islice((s for s in dear if reaches(b.market, s.market)), PER_GOOD):
                if b.market != s.market and s.sell >= b.buy * (1 + cfg.min_margin):
                    key = (b.market, s.market)
                    goods.setdefault(key, []).append((b, s))
                    bound[key] = bound.get(key, 0.0) + (s.sell - b.buy) * min(capacity, b.volume * 3, s.volume * 4)
    return [(key, goods[key]) for key in sorted(bound, key=lambda k: -bound[k])]
