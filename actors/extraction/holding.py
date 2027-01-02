"""A site's kept goods (`site.keep`, the goods with mode keep): held in their extractor's hold, and what a transfer
may take of them."""
from typing import Any

from actors.extraction.site import SiteSpec
from actors.extraction.stand import SiteStandState


def kept_of(site: SiteSpec) -> set[str]:
    """The goods the site holds back: `site.keep` (in the extractor's hold, else the backup)."""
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
