"""One addition to the probes' queues, and the waterline left behind (pure)."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple

from actors.market_rank.queues import Coords, Probe, kept, load, may, ordered
from actors.market_rank.weights import RankWeights
from actors.scout.probe_state import QueuedRead


class Pick(NamedTuple):
    probe: Probe
    market: str
    score: float


@dataclass
class Addition:
    picks: list[Pick]
    plans: list[tuple[Probe, list[QueuedRead]]]  # the probes whose queue changes, with what it becomes
    queued: int  # reads queued before it (less the dropped ones)
    eligible: int  # reads with a score that some probe could serve
    waterline: float  # the best eligible score not queued (0: none)
    waterline_market: str | None
    unserved: int  # reads with a score in systems without a probe
    unserved_best: float
    longest: int = 0  # reads on the longest queue after it


class _Queues:
    """The open probes' queues being added to, by system."""

    def __init__(self, probes: list[Probe], score: dict[str, float], read_at: dict, coords: Coords,
                 w: RankWeights, now: datetime | None):
        self.score, self.coords, self.w, self.now = score, coords, w, now
        self.stationed = {p.station for p in probes if p.station is not None}
        self.there: dict[str, list[Probe]] = defaultdict(list)
        for p in probes:
            self.there[p.system].append(p)
        self.probes = probes
        self.queues = {p.key: kept(p, score, read_at, self.stationed) if p.open else [] for p in probes}
        self.added: set[str] = set()

    def markets(self) -> set[str]:
        return {read.market for queue in self.queues.values() for read in queue}

    def count(self) -> int:
        return sum(map(len, self.queues.values()))

    def servers(self, market: str, system: str) -> list[Probe]:
        return [p for p in self.there.get(system, ()) if may(p, market, self.stationed)]

    def add(self, market: str, system: str) -> Pick:
        """To the probe of its system that would be there soonest."""
        p = min(self.servers(market, system),
                key=lambda p: (load(p, self.queues[p.key], market, self.coords, self.w), p.ship))
        self.queues[p.key].append(QueuedRead(market=market, since=self.now))
        self.added.add(p.key)
        return Pick(p, market, self.score[market])

    def plans(self) -> list[tuple[Probe, list[QueuedRead]]]:
        found = []
        for p in self.probes:
            queue = self.queues[p.key]
            if p.key in self.added:
                queue = ordered(p, queue, self.score, self.coords, self.w)
            if p.open and tuple(queue) != p.queue:
                found.append((p, queue))
        return found


def choose(probes: list[Probe], score: dict[str, float], systems: dict[str, str], coords: Coords, w: RankWeights,
           read_at: dict[str, datetime | None] | None = None, now: datetime | None = None) -> Addition:
    """The next addition: the highest scoring reads not queued that a probe can serve, up to the limit less what is
    queued, each on a probe of its system. `systems`: market -> system."""
    queues = _Queues(probes, score, read_at or {}, coords, w, now)
    queued = queues.markets()
    count = queues.count()
    served = {m for m in score if m in queued or queues.servers(m, systems[m])}
    waiting = sorted(served - queued, key=lambda m: (-score[m], m))
    room = max(0, w.queue_limit - count)
    picks = [queues.add(market, systems[market]) for market in waiting[:room]]
    left = waiting[room] if len(waiting) > room else None
    unserved = [v for m, v in score.items() if m not in served]
    return Addition(picks, queues.plans(), count, len(served), 0.0 if left is None else score[left], left,
                    len(unserved), max(unserved, default=0.0), max(map(len, queues.queues.values()), default=0))
