"""The probes' queues (pure): which reads a probe may hold, which to drop, whom a new one goes to, and the order a
probe takes its own in (the next: the most score for the flight there)."""
from datetime import datetime
from typing import NamedTuple

from actors.market_rank.weights import RankWeights
from actors.scout.probe_state import QueuedRead
from actors.timed_reads import flight_seconds

Coords = dict[str, tuple[int, int]]


class Probe(NamedTuple):
    key: str  # the top-level actor its probe state is in
    ship: str
    system: str
    at: str | None  # its waypoint (or where it is flying to)
    queue: tuple[QueuedRead, ...]
    head: str | None  # the queued market it is at or on its way to: stays first
    open: bool  # not paused: can be given reads
    speed: int
    only: frozenset[str] | None  # the markets it may read (None: any of its system)
    station: str | None = None  # the one market it stands at
    avoid: str | None = None  # it just failed to read this one


def may(p: Probe, market: str, stationed: set[str]) -> bool:
    """A stationed probe reads its market only; the others leave the markets with a probe of their own to it."""
    if market == p.avoid or not p.open:
        return False
    if p.station is not None:
        return market == p.station
    return market not in stationed and (p.only is None or market in p.only)


def kept(p: Probe, score: dict[str, float], read_at: dict[str, datetime | None], stationed: set[str]) -> list:
    """The reads of `p` still wanted: not those read since they were queued (or with no score any more: just read,
    wanted by a freighter, stopped) nor those it may no longer hold. The one it is on always stays."""
    def wanted(read: QueuedRead) -> bool:
        last = read_at.get(read.market)
        stale = read.since is not None and last is not None and last > read.since
        return read.market in score and not stale and may(p, read.market, stationed)
    return [read for read in p.queue if read.market == p.head or wanted(read)]


def _minutes(p: Probe, origin: str | None, market: str, coords: Coords, w: RankWeights) -> float:
    seconds = flight_seconds(origin, market, p.speed, coords) if origin else None
    return w.flight_half if seconds is None else seconds / 60


def load(p: Probe, queue: list[QueuedRead], market: str, coords: Coords, w: RankWeights) -> float:
    """Minutes of flight until `p` would be at `market`, after its queue."""
    at, total = p.at, 0.0
    for stop in [read.market for read in queue] + [market]:
        total += _minutes(p, at, stop, coords, w)
        at = stop
    return total


def ordered(p: Probe, queue: list[QueuedRead], score: dict[str, float], coords: Coords,
            w: RankWeights) -> list[QueuedRead]:
    """The head, then each time the read with the most score / (1 + flight / `flight_half`) from the one before."""
    found = [read for read in queue if read.market == p.head]
    left = [read for read in queue if read.market != p.head]
    at = found[0].market if found else p.at
    while left:
        best = max(left, key=lambda r: (score.get(r.market, 0.0) / (1 + _minutes(p, at, r.market, coords, w)
                                                                    / w.flight_half), r.market))
        left.remove(best)
        found.append(best)
        at = best.market
    return found
