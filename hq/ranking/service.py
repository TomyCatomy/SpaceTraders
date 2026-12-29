"""The loop: read the cache and rank in a thread, post the picks to the probes, record the waterline."""
import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from datetime import timedelta

from sqlalchemy.pool import StaticPool

from actors.market_rank import (
    Addition,
    CacheSource,
    Probe,
    RankStore,
    RankWeights,
    Snapshot,
    base_scores,
    choose,
    jumps_from,
    scores,
    select,
    weights_of,
)
from actors.scout.tiers import Tiers, tiers_of
from actors.timed_reads import Board
from hq.ranking.history import History
from hq.ranking.learned import Learned
from hq.ranking.outbox import Outbox
from hq.ranking.probes import probes_of, queue
from hq.ranking.stationing import fill
from runtime.actor import StepContext
from runtime.clock import Clock
from runtime.rank_settings import RankSettings
from runtime.supervisor import Supervisor

log = logging.getLogger("ranking")
EVERY = 60.0  # seconds between additions
SLOW = 30_000  # ms: an addition that takes longer is worth a warning


class Ranker:
    def __init__(self, engine, supervisor: Supervisor, clock: Clock, weights: RankWeights = RankWeights(),
                 store: RankStore | None = None, board: Board | None = None):
        self.supervisor, self.clock, self.defaults = supervisor, clock, weights
        self.outbox = Outbox(supervisor)
        self.settings = RankSettings(engine)
        self.reload()
        self.board = board  # the freighters' wanted reads: theirs, not ranked
        self.store = store or RankStore(engine)
        self.source = CacheSource(engine, weights.trading_cargo)
        self.history = History(engine)
        self.learned = Learned(engine, self.store)
        self._threaded = not isinstance(engine.pool, StaticPool)  # an in-memory test database has one connection

    def reload(self) -> None:
        """The weights: HQ_RANKING's, under what was set while running."""
        found = self.settings.get()  # stored as floats: each back to its weight's type
        self.weights = replace(self.defaults, **{k: type(getattr(self.defaults, k))(v) for k, v in found.items()
                                                 if hasattr(self.defaults, k)})  # not one since retired

    async def tick(self) -> Addition:
        started, now = time.perf_counter(), self.clock.now()
        self.reload()
        snapshot = await self._off_loop(self.source.read, now, self.weights)
        weight, stations = await self._bases(snapshot, now)
        fill(self.outbox, self.store, stations, self._probes(snapshot, now), snapshot, self.weights)
        probes = self._probes(snapshot, now)  # as stationed
        # Read again after the probes: a read one finished while this pass ran must not be queued anew.
        snapshot = await self._off_loop(self.source.reread, snapshot)
        tiers = tiers_of(self.supervisor)
        smart = await self._off_loop(self.learned.priorities, snapshot, now, self.weights)
        found = await self._off_loop(self._rank, snapshot, weight, probes, tiers, now, smart)
        for probe, reads in found.plans:  # never waited for: a probe's step may take minutes
            queue(self.outbox, probe, reads, snapshot.shipyards)
        spent = int((time.perf_counter() - started) * 1000)
        self.history.add(now, found, spent)
        self._report(spent, found, probes, len(stations))
        return found

    def _probes(self, snapshot: Snapshot, now) -> list[Probe]:
        return probes_of(self.supervisor.running(), snapshot, now, self.outbox)

    def _report(self, spent: int, found: Addition, probes: list[Probe], stations: int) -> None:
        log.log(logging.WARNING if spent > SLOW else logging.INFO,
                "ranked in %d ms: queued %d + %d of %d reads (longest queue %d), waterline %.0f (%s), %d unserved, "
                "%d/%d stations, %d probes yet to take theirs", spent, found.queued, len(found.picks), found.eligible,
                found.longest, found.waterline, found.waterline_market, found.unserved,
                sum(p.station is not None for p in probes), stations, len(self.outbox.pending))

    async def _bases(self, snapshot: Snapshot, now) -> tuple[dict[str, float], list[str]]:
        """(the markets' queueing weights, the stations best first): the stored ones, anew after `base_hours`."""
        base, stations, at = await self._off_loop(self.store.bases)
        if at is None or now - at >= timedelta(hours=self.weights.base_hours):
            systems = {m.symbol: m.system for m in snapshot.markets if m.symbol in snapshot.goods}  # read ones
            base = await self._off_loop(base_scores, snapshot.goods, systems, snapshot.links, snapshot.unbuilt,
                                        self.weights.base_reach)
            stations = set(select(base, stations, self.weights))
            await self._off_loop(self.store.save_bases, base, stations, now)
        ordered = sorted(stations, key=lambda m: (-base[m], m))
        return weights_of(base, self.weights), ordered

    async def _off_loop(self, work, *args):
        return await asyncio.to_thread(work, *args) if self._threaded else work(*args)

    def _rank(self, snapshot: Snapshot, weight: dict[str, float], probes: list[Probe], tiers: Tiers | None,
              now, smart: dict[str, float] | None) -> Addition:
        jumps = jumps_from(snapshot.traders, snapshot.links, snapshot.unbuilt)
        score = scores(snapshot.markets, weight, jumps, tiers, now, self.weights, snapshot.visits, smart)
        for want in [] if self.board is None else self.board.wants(now):
            score.pop(want.market, None)
        systems = {m.symbol: m.system for m in snapshot.markets}
        read_at = {m.symbol: m.read_at for m in snapshot.markets}
        return choose(probes, score, systems, snapshot.coords, self.weights, read_at, now)

    async def run(self) -> None:
        while True:
            started = time.monotonic()
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 - the next minute tries again
                log.exception("ranking failed")
            # Real time: a service is no actor, and a test's fake clock must not be moved on by it.
            await asyncio.sleep(max(1.0, EVERY - (time.monotonic() - started)))  # one a minute, start to start

    @asynccontextmanager
    async def running(self) -> AsyncIterator["Ranker"]:
        task = asyncio.create_task(self.run(), name="market-ranking")
        try:
            yield self
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


@asynccontextmanager
async def ranking_service(weights: dict, engine, context: StepContext,
                          supervisor: Supervisor) -> AsyncIterator[Ranker | None]:
    """The running `Ranker` of HQ, or None when market reads are not ranked (`context.ranked` is None)."""
    if context.ranked is None:
        yield None
        return
    ranker = Ranker(engine, supervisor, context.clock, RankWeights.from_dict(weights), context.ranked,
                    context.errands)
    async with ranker.running():
        yield ranker
