"""The timed reads' service: reads each wanted market shortly before it is needed, wherever one of our ships is, and
sends probes after the rest (`actors/timed_reads/`). Reads are capped at `per_minute`."""
import asyncio
import logging
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from actors.fetch import FetchMarketState
from actors.scout import all_scouting_probes
from actors.timed_reads import Board, ErrandRules, Want, assign
from client.client import Client
from client.scheduler import Priority, request_priority, request_source
from hq.timed_places import coords_of, probe_at, ship_present
from hq.timed_wake import wake
from runtime.cache import SqlFetchCache
from runtime.clock import Clock
from runtime.supervisor import Supervisor

log = logging.getLogger("timed_reads")
RETRY = timedelta(seconds=30)


@dataclass(frozen=True)
class TimedSettings:
    per_minute: int = 10  # most timed reads a minute (of about 120 requests); 0: none, and no errands
    fresh: timedelta = timedelta(seconds=240)  # a read this close before the moment is good enough
    rules: ErrandRules = field(default_factory=ErrandRules)
    tick: float = 5.0

    @classmethod
    def of(cls, per_minute: int, lead: float, max_errands: int) -> "TimedSettings":
        return cls(per_minute, rules=ErrandRules(lead=timedelta(seconds=lead), max_errands=max_errands))


class TimedReads:
    def __init__(self, board: Board, api: Client, cache: SqlFetchCache, supervisor: Supervisor, clock: Clock,
                 settings: TimedSettings = TimedSettings()):
        self.board, self.api, self.cache, self.supervisor, self.clock = board, api, cache, supervisor, clock
        self.settings = settings
        self.sent = 0  # timed reads made since HQ started
        self.failed = 0
        self._recent: deque[datetime] = deque()
        self._reading: dict[str, asyncio.Task] = {}
        self._tried: dict[str, datetime] = {}  # market -> the last timed read of it
        self._asked = asyncio.Event()

    def want(self, owner: str, wants: list[Want]) -> None:
        self.board.replace(owner, wants)
        self._asked.set()

    def fresh(self, want: Want) -> bool:
        view = self.cache.reader.market(want.market)
        return view is not None and view.prices_at is not None and view.prices_at >= want.by - self.settings.fresh

    async def tick(self) -> None:
        now = self.clock.now()
        unmet = [w for w in self.board.wants(now) if not self.fresh(w)] if self.settings.per_minute else []
        self._read_due(unmet, now)
        self._send_probes(unmet, now)

    def _read_due(self, unmet: list[Want], now: datetime) -> None:
        while self._recent and now - self._recent[0] >= timedelta(minutes=1):
            self._recent.popleft()
        for want in unmet:
            if len(self._recent) >= self.settings.per_minute:
                return
            if now < want.by - self.settings.rules.lead or want.market in self._reading:
                continue
            if now - self._tried.get(want.market, now - RETRY) < RETRY:
                continue  # it brought no prices (the ship had gone?): not again at once
            if ship_present(self.cache.reader, want.market, now):
                self._recent.append(now)
                self._tried[want.market] = now
                self._reading[want.market] = asyncio.create_task(self.read(want.system, want.market))

    async def read(self, system: str, market: str) -> None:
        request_priority.set(Priority.AHEAD)
        request_source.set("timed_read")
        try:
            result = await self.api.systems.get_market(system, market)
            self.cache.store(FetchMarketState(system=system, waypoint=market, result=result,
                                              fetched_at=self.clock.now()))
            self.sent += 1
        except Exception as error:  # noqa: BLE001 - the next tick tries again while the want lasts
            self.failed += 1
            log.warning("timed read of %s failed: %s", market, error)
        finally:
            self._reading.pop(market, None)

    def _send_probes(self, unmet: list[Want], now: datetime) -> None:
        if not unmet:
            self.board.errands = {}
            return
        systems = {w.system for w in unmet}
        live = self.supervisor.running()
        probes = [at for p in all_scouting_probes(live) if p.system in systems
                  and (at := probe_at(self.cache.reader, p, now)) is not None]
        coords = coords_of(self.cache.reader, systems)
        self.board.errands = assign(unmet, probes, coords, now, self.settings.rules, self.board.errands)
        wake(self.supervisor, live, self.board.errands, now)

    async def run(self) -> None:
        while True:
            if not self.board.owners:
                self._asked.clear()
                self.board.errands = {}
                await self._asked.wait()
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 - scouting goes on without it
                log.exception("timed reads tick failed")
            # Real time: a service is no actor, and a test's fake clock must not be moved on by it.
            await asyncio.sleep(self.settings.tick)

    @asynccontextmanager
    async def running(self) -> AsyncIterator["TimedReads"]:
        task = asyncio.create_task(self.run(), name="timed-reads")
        try:
            yield self
        finally:
            for pending in (task, *self._reading.values()):
                pending.cancel()
                with suppress(asyncio.CancelledError):
                    await pending
