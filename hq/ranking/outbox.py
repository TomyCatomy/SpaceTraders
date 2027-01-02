"""
The ranking's changes to probes, posted without waiting for them: a probe takes them after its step in flight, which
may be minutes away (a BACKGROUND request waiting for its API slot). Until then `view` shows the next pass the probe
with them made, so nothing is queued or stationed twice and the queue limit counts them. They are held in memory only:
after a restart the next pass works them out anew.
"""
import asyncio
import logging

from actors.scout.probe_state import ScoutProbeState
from runtime.actor import Change
from runtime.state import BaseState
from runtime.supervisor import Supervisor

log = logging.getLogger("ranking")


class Outbox:
    def __init__(self, supervisor: Supervisor):
        self.supervisor = supervisor
        self.pending: dict[str, list[Change]] = {}  # actor id -> the changes it has yet to take, oldest first

    def post(self, key: str, change: Change) -> None:
        """One submission per actor: later changes join it, so a long step piles nothing up in the runner."""
        if (waiting := self.pending.get(key)) is not None:
            waiting.append(change)
            return
        changes = self.pending[key] = [change]
        try:
            future = self.supervisor.post(key, lambda state: self._take(key, state))
        except KeyError:  # the actor was removed meanwhile
            self.pending.pop(key, None)
            return
        future.add_done_callback(lambda done: self._settled(key, changes, done))

    def view(self, key: str, probe: ScoutProbeState) -> ScoutProbeState:
        """`probe` as it will be once it has taken what waits for it (a shallow copy: changes only assign)."""
        if key not in self.pending:
            return probe
        seen = probe.model_copy()
        for change in self.pending[key]:
            change(seen)
        return seen

    def _take(self, key: str, state: BaseState) -> None:
        for change in self.pending.pop(key, ()):  # popped with the commit: never seen made and waiting
            change(state)

    def _settled(self, key: str, changes: list[Change], done: asyncio.Future) -> None:
        if not done.cancelled() and (error := done.exception()) is not None:
            level = logging.INFO if isinstance(error, RuntimeError) else logging.WARNING  # RuntimeError: stopped
            log.log(level, "ranking: actor %s did not take its reads: %s", key, error)
        if self.pending.get(key) is changes:  # never taken (the actor stopped)
            del self.pending[key]
