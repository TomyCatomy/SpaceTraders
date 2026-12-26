"""`ScriptController`: tick, apply the decided actions, log them, save, and wait for the next event."""
import logging
from datetime import datetime
from pathlib import Path

from scripts.common.actions import Action
from scripts.common.api import HqUnavailable, Result
from scripts.common.progress import Decision, Record, save_record
from scripts.common.runtime import HqRuntime
from scripts.common.waker import NextEvent, Waker, next_event_within


class ScriptController:
    """A front end of HQ over its HTTP API only. Every action is logged as a `Decision` (waiting reasons only when
    they change); `report` (JSON, plus markdown) is rewritten each tick and resumes a run."""

    log = logging.getLogger("scripts")

    def __init__(self, rt: HqRuntime, progress: Record, tick_seconds: float, report: Path | None = None):
        self.rt, self.progress, self.tick_seconds, self.report = rt, progress, tick_seconds, report

    async def run(self, next_event: NextEvent = next_event_within) -> Record:
        """Tick until it says it is done; between ticks wait for the Waker."""
        self.starting(self.rt.clock.now())
        self.save()  # this run counts even if killed before its first look ends
        async with Waker(self.rt, self.tick_seconds, next_event, self.urgent) as waker:
            while not await self._ticked():
                await waker.wait()
        return self.progress

    async def _ticked(self) -> bool:
        """`tick`, or False when HQ did not answer one of its reads: what was done is saved, the next tick looks
        again (commands are never sent twice from here, see `HqClient`)."""
        try:
            return await self.tick()
        except HqUnavailable as error:
            self.log.warning("HQ did not answer, the rest of this tick is skipped: %s", error)
            self.save()
            return False

    def starting(self, now: datetime) -> None:
        self.progress.started_at = self.progress.started_at or now
        self.progress.runs += 1
        self.progress.reach(self.progress.phase, now)

    async def urgent(self) -> bool:
        """Whether to tick at once, asked at every event of HQ."""
        return False

    async def tick(self) -> bool:
        raise NotImplementedError

    def summary(self) -> str:
        raise NotImplementedError

    async def apply(self, action: Action, now: datetime) -> None:
        if action.waiting:
            if self.progress.waits.get(action.key) != action.text and not action.quiet:
                self.progress.waits[action.key] = action.text
                self.note(now, action.key, f"wait: {action.text}")
            return
        result = None
        if action.command is not None:
            self.progress.attempts[action.key] = now
            result = await self.rt.hq.execute(action.command)
        ok = None if result is None else self.accepted(action, result)
        self.progress.waits.pop(action.key, None)
        if ok is False or not action.quiet:
            self.note(now, action.key, action.text, ok, None if result is None else result.error)
        if ok is not False:
            await self.applied(action, now)

    def accepted(self, action: Action, result: Result) -> bool:
        return result.ok

    async def applied(self, action: Action, now: datetime) -> None:
        """What follows a command HQ accepted (or an action with none)."""
        if action.milestone:
            self.progress.reach(action.milestone, now)
        if action.advance is not None and action.advance != self.progress.phase:
            self.progress.phase = action.advance
            self.progress.reach(action.advance, now)
            self.progress.waits.clear()  # the last phase's reasons to wait are over

    def note(self, now: datetime, key: str, text: str, ok: bool | None = None, error: str | None = None) -> None:
        self.progress.decisions.append(Decision(at=now, phase=self.progress.phase, key=key, text=text, ok=ok,
                                                error=error))
        self.log.info("[%s] %s%s", self.progress.phase, text, "" if ok is not False else f" -> FAILED: {error}")

    def save(self) -> None:
        if self.report is not None:
            save_record(self.progress, self.report)
            self.report.with_suffix(".md").write_text(self.summary())
