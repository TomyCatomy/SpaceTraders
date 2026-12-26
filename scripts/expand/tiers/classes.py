"""Which tier each priced market is in (pure), and the targets that follow from the hours left."""
from collections import defaultdict
from dataclasses import dataclass, field

from scripts.common.haul.model import BUYS_FROM, SELLS_TO, Quote
from scripts.common.haul.universe import Universe
from scripts.expand.tier_settings import NEVER, TierSettings

FAST, MIDDLE, SLOW = "fast", "middle", "slow"
LOT = 40  # units `intra_profit` is per


def intra_markets(universe: Universe, systems: set[str], least: int) -> set[str]:
    """Markets of `systems` a shuttle can trade: one side of a pair inside the system making `least` on a lot."""
    buys: dict[tuple[str, str], list[Quote]] = defaultdict(list)
    sales: dict[tuple[str, str], list[Quote]] = defaultdict(list)
    for market, goods in universe.quotes.items():
        if (system := market.rsplit("-", 1)[0]) not in systems:
            continue
        for q in goods.values():
            if q.good != "FUEL":
                if q.listing in BUYS_FROM:
                    buys[system, q.good].append(q)
                if q.listing in SELLS_TO:
                    sales[system, q.good].append(q)
    found: set[str] = set()
    for key, offers in buys.items():
        for b in offers:
            for s in sales.get(key, ()):
                if s.market != b.market and (s.sell - b.buy) * LOT >= least:
                    found |= {b.market, s.market}
    return found


@dataclass
class Targets:
    """What HQ is told: `default` for the markets not in `ages`."""
    default: float
    ages: dict[str, float] = field(default_factory=dict)

    def tier(self, market: str, cfg: TierSettings) -> str:
        age = self.ages.get(market, self.default)
        return FAST if age <= cfg.fast_age else MIDDLE if age <= cfg.middle_age else SLOW


def targets(values: dict[str, float], used: set[str], hours: float, cfg: TierSettings) -> Targets:
    """`values`: market -> its best freighter pair; `used`: markets shuttles or haul legs work. Near the reset only
    the fast tier is read, then nothing."""
    if hours < cfg.stop_hours:
        return Targets(NEVER)
    fast = used | {m for m, v in values.items() if v >= cfg.fast_pair}
    if hours < cfg.fast_only_hours:
        return Targets(NEVER, dict.fromkeys(fast, cfg.fast_age))
    ages = dict.fromkeys((m for m, v in values.items() if v >= cfg.middle_pair), cfg.middle_age)
    return Targets(cfg.slow_age, ages | dict.fromkeys(fast, cfg.fast_age))


class Hold:
    """A market takes a faster tier at once, a slower one only after `demote_seconds` in it."""

    def __init__(self) -> None:
        self._kept: dict[str, float] = {}  # market -> the target in force
        self._since: dict[str, float] = {}  # market -> since when it has wanted a slower one

    def apply(self, wanted: Targets, now: float, cfg: TierSettings) -> Targets:
        if wanted.default != cfg.slow_age:  # near the reset: the targets as they are
            self._kept, self._since = {}, {}
            return wanted
        ages = {}
        for market in wanted.ages.keys() | self._kept.keys():
            new, old = wanted.ages.get(market, wanted.default), self._kept.get(market)
            if old is not None and new > old and now - self._since.setdefault(market, now) < cfg.demote_seconds:
                new = old
            else:
                self._since.pop(market, None)
            if new != wanted.default:
                ages[market] = new
        self._kept = ages
        return Targets(wanted.default, ages)
