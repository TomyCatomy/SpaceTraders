"""The (buy market, sell market) pairs worth pricing, and the goods each can carry."""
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


def pairs(buys: dict[str, list[Quote]], sales: dict[str, list[Quote]], cfg: HaulConfig, best: int,
          capacity: int, claimed: frozenset = frozenset()) -> Pairs:
    """The `best` pairs, unclaimed goods only, by a rough bound on what a hold of `capacity` could earn there."""
    goods: dict[tuple[str, str], list[tuple[Quote, Quote]]] = {}
    bound: dict[tuple[str, str], float] = {}
    for good, offers in buys.items():
        cheap = sorted(free(offers, "B", claimed), key=lambda q: q.buy)[:PER_GOOD]
        dear = sorted(free(sales.get(good, []), "S", claimed), key=lambda q: -q.sell)[:PER_GOOD]
        for b in cheap:
            for s in dear:
                if b.market != s.market and s.sell >= b.buy * (1 + cfg.min_margin):
                    key = (b.market, s.market)
                    goods.setdefault(key, []).append((b, s))
                    bound[key] = bound.get(key, 0.0) + (s.sell - b.buy) * min(capacity, b.volume * 3, s.volume * 4)
    return [(key, goods[key]) for key in sorted(bound, key=lambda k: -bound[k])[:best]]
