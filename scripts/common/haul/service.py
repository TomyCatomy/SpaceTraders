"""`HaulService`: hauling until told to stop, never beside another hauler on the same report.

Two guards: a lock next to the report (`<report>.lock`, freed by the system when its process dies), and the report
itself, which a hauler rewrites every tick: one that changed recently is watched for `quiet` seconds, and one changed by
someone else while hauling makes this one stand down. The second also sees a hauler that takes no lock."""
import asyncio
import fcntl
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import IO

from scripts.common.haul.config import HaulConfig
from scripts.common.haul.controller import HaulController
from scripts.common.haul.hq import HaulHq

log = logging.getLogger("haul")
QUIET = 90.0  # watched this long (a tick is 20 s)
RECENT = 600.0  # an older report is nobody's


def lock(report: Path) -> IO | None:
    """The report's lock, held until the file is closed; None: another process hauls on it."""
    handle = report.with_suffix(".lock").open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def _written(report: Path) -> int | None:
    return report.stat().st_mtime_ns if report.is_file() else None


class HaulService:
    def __init__(self, hq: HaulHq, report: Path, settings: Callable[[], HaulConfig], now: Callable[[], datetime],
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, quiet: float = QUIET):
        self.hq, self.report, self.settings, self.now = hq, report, settings, now
        self.sleep, self.quiet = sleep, quiet
        self.standing_by = False

    async def run(self, stop: asyncio.Event) -> None:
        """Until `stop` (the tick under way ends first), or switched off with every ship given back."""
        while not stop.is_set():
            handle = lock(self.report)
            try:
                if handle is not None and await self._alone(stop):
                    if not await self._haul(stop):
                        return
                else:
                    self._stand_by()
            finally:
                if handle is not None:
                    handle.close()
            await self._pause(stop, self.quiet)

    async def _alone(self, stop: asyncio.Event) -> bool:
        """Whether nobody else writes the report (watched if it was written lately)."""
        before = _written(self.report)
        if before is None or time.time() - before / 1e9 > RECENT:
            return True
        await self._pause(stop, self.quiet)
        return not stop.is_set() and _written(self.report) == before

    def _stand_by(self) -> None:
        if not self.standing_by:
            log.warning("another hauler runs on %s: standing by until it stops", self.report)
        self.standing_by = True

    async def _haul(self, stop: asyncio.Event) -> bool:
        """Tick until stopped or another hauler shows up (True), or switched off and done (False)."""
        self.standing_by = False
        controller = HaulController(self.hq, self.report, self.settings, self.now)  # reads what the last one left
        written = _written(self.report)
        while not stop.is_set():
            if _written(self.report) != written:
                self._stand_by()
                return True
            if not await self._tick(controller):
                return False
            written = _written(self.report)
            await self._pause(stop, self.settings().tick_seconds)
        return True

    async def _tick(self, controller: HaulController) -> bool:
        try:
            return await controller.tick()
        except Exception as error:  # beside another script: a failed look must not end hauling
            log.warning("%s: %s; looking again", type(error).__name__, error)
            return True

    async def _pause(self, stop: asyncio.Event, seconds: float) -> None:
        waits = [asyncio.ensure_future(stop.wait()), asyncio.ensure_future(self.sleep(seconds))]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()
