"""A site's kept goods (`site.keep`, the goods with mode keep): held in the store, else in their extractor's hold, and
what a transfer may take of them."""
from typing import Any

from actors.extraction.site import SiteSpec
from actors.extraction.stand import SiteStandState


def kept_of(site: SiteSpec) -> set[str]:
    """The goods the site holds back: `site.keep` (in the store, else its extractor's hold, else the backup)."""
    return set(site.keep)


def wanted(diversions: list[Any], node: SiteStandState) -> dict[str, int]:
    """Units of each diverted good the waiting transport still loads for its reservation (diversion.py)."""
    out: dict[str, int] = {}
    for d in diversions:
        if node.ship in d.reserved:
            out[d.good] = out.get(d.good, 0) + d.reserved[node.ship]
    left = {g: n - node.cargo.get(g, 0) for g, n in out.items()}
    return {g: n for g, n in left.items() if n > 0}


def pick(goods: dict[str, int], want: dict[str, int], kept: set[str]) -> tuple[str, int] | None:
    """What a giver hands a taker: a wanted (diverted) good first, at most the units wanted, else the most plentiful
    good that is not kept. None if there is nothing."""
    for good in sorted(want):
        if goods.get(good, 0) > 0:
            return good, min(goods[good], want[good])
    rest = {g: n for g, n in goods.items() if g not in kept and n > 0}
    return _max(rest) if rest else None


def _max(goods: dict[str, int]) -> tuple[str, int]:
    good = max(goods, key=lambda g: (goods[g], g))
    return good, goods[good]


def to_store(goods: dict[str, int], kept: set[str]) -> tuple[str, int] | None:
    """What a giver puts into the store: kept goods first, else the most plentiful good."""
    mine = {g: n for g, n in goods.items() if g in kept and n > 0}
    rest = {g: n for g, n in goods.items() if n > 0}
    return _max(mine) if mine else _max(rest) if rest else None


def held_in(s: Any, site: SiteSpec) -> int:
    """Units of kept goods the site's store held at the latest RUN step."""
    kept = kept_of(site)
    return sum(n for g, n in s.held.get(site.waypoint, {}).items() if g in kept)
