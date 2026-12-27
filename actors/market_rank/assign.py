"""Which queued read goes to which probe, and the waterline left behind (pure)."""
import math
from collections import defaultdict
from dataclasses import dataclass
from typing import NamedTuple

from actors.market_rank.weights import RankWeights
from actors.timed_reads import flight_seconds

Coords = dict[str, tuple[int, int]]


class Probe(NamedTuple):
    key: str  # the top-level actor its probe state is in
    ship: str
    system: str
    at: str | None  # its waypoint
    queued: str | None  # the read it holds
    free: bool  # can be given one now
    speed: int
    only: frozenset[str] | None  # the markets it may read (None: any of its system)
    station: str | None = None  # the one market it stands at
    avoid: str | None = None  # it just failed to read this one


class Pick(NamedTuple):
    probe: Probe
    market: str
    score: float


@dataclass
class Addition:
    picks: list[Pick]
    queued: int  # probe reads queued before it
    eligible: int  # reads with a score that some probe could serve
    waterline: float  # the best eligible score not queued (0: none)
    waterline_market: str | None
    unserved: int  # reads with a score in systems without a probe
    unserved_best: float


def _may(p: Probe, market: str, stationed: set[str]) -> bool:
    """A stationed probe reads its market only; the others leave the markets with a probe of their own to it."""
    if market == p.avoid:
        return False
    if p.station is not None:
        return market == p.station
    return market not in stationed and (p.only is None or market in p.only)


def _best_pairs(probes: list[Probe], markets: list[str], score: dict[str, float], coords: Coords,
                stationed: set[str], w: RankWeights) -> list[Pick]:
    """One system: the (probe, market) worth most with the flight counted, then the next, each used once."""
    options = []
    for p in probes:
        for m in markets:
            if _may(p, m, stationed):
                seconds = flight_seconds(p.at, m, p.speed, coords) if p.at else None
                minutes = w.flight_half if seconds is None else seconds / 60
                options.append((score[m] / (1 + minutes / w.flight_half), m, p))
    picks, busy, taken = [], set(), set()
    for _, market, p in sorted(options, key=lambda o: (-o[0], o[1], o[2].ship)):
        if p.ship not in busy and market not in taken:
            busy.add(p.ship)
            taken.add(market)
            picks.append(Pick(p, market, score[market]))
    return picks


def choose(probes: list[Probe], score: dict[str, float], systems: dict[str, str], coords: Coords,
           w: RankWeights) -> Addition:
    """The next addition to the queue: each free probe's best read, the highest scoring of them up to the limit less
    what is queued. `systems`: market -> system."""
    queued = {p.queued for p in probes if p.queued is not None}
    stationed = {p.station for p in probes if p.station is not None}
    there: dict[str, list[Probe]] = defaultdict(list)
    for p in probes:
        there[p.system].append(p)
    open_by: dict[str, list[str]] = defaultdict(list)
    for market in score:
        if market not in queued:
            open_by[systems[market]].append(market)
    picks = [pick for system, markets in open_by.items()
             for pick in _best_pairs([p for p in there.get(system, []) if p.free], markets, score, coords,
                                     stationed, w)]
    count = sum(p.queued is not None for p in probes)
    picks = sorted(picks, key=lambda k: (-k.score, k.market))[:max(0, w.queue_limit - count)]
    return _addition(picks, count, score, systems, there, queued | {k.market for k in picks}, stationed)


def _servable(market: str, probes: list[Probe], stationed: set[str]) -> bool:
    return any(_may(p, market, stationed) for p in probes)


def _addition(picks: list[Pick], count: int, score: dict[str, float], systems: dict[str, str],
              there: dict[str, list[Probe]], queued: set[str], stationed: set[str]) -> Addition:
    served = {m for m in score if _servable(m, there.get(systems[m], []), stationed)}
    left = max((m for m in served if m not in queued), key=lambda m: (score[m], m), default=None)
    unserved = [v for m, v in score.items() if m not in served]
    return Addition(picks, count, len(served), 0.0 if left is None else score[left], left, len(unserved),
                    max(unserved, default=-math.inf) if unserved else 0.0)
