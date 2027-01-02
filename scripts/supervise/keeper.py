"""The children the orchestrator keeps: started again after they end, HQ also after it stops answering."""
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime

from scripts.supervise import plan
from scripts.supervise.health import FAILURES, GRACE
from scripts.supervise.process import Child, Spawn, end_orphan
from scripts.supervise.record import SuperviseRecord

log = logging.getLogger("supervise")


class Keeper:
    def __init__(self, options: plan.Options, record: SuperviseRecord, now: Callable[[], datetime],
                 sleep: Callable[[float], Awaitable[None]], start: Spawn,
                 healthy: Callable[[str], Awaitable[bool]]):
        self.o, self.record, self.now, self.sleep = options, record, now, sleep
        self.start, self.healthy = start, healthy
        self.children: dict[str, Child] = {}
        self._silent = 0

    def child(self, name: str, argv: list[str], env: dict[str, str] | None = None) -> Child:
        if name not in self.children:
            self.children[name] = Child(name, argv, env or {}, self.o.log(name), self.start)
        return self.children[name]

    def ran(self, child: Child) -> int | None:
        """Start it if it does not run; its exit code when it has just ended."""
        code = child.ended(self.now())
        if code is None:
            if child.start(self.now()):
                log.info("started %s (pid %s, log %s)", child.name, child.handle.pid, child.log)
            return None
        if code != 0:
            self.record.restarts[child.name] = self.record.restarts.get(child.name, 0) + 1
            log.warning("%s ended with %s: started again after a pause", child.name, code)
        return code

    async def keep_hq(self) -> None:
        hq = self.child("hq", plan.hq_argv(), plan.hq_env(self.o))
        if hq.handle is None and hq.not_before is None and await self.healthy(self.o.hq_url):
            raise RuntimeError(f"something else already answers at {self.o.hq_url}: stop it, or give --port")
        self.ran(hq)
        if hq.handle is None or (self.now() - hq.started_at).total_seconds() < GRACE:
            self._silent = 0
            return
        self._silent = 0 if await self.healthy(self.o.hq_url) else self._silent + 1
        if self._silent >= FAILURES:
            log.warning("HQ does not answer: restarting it")
            await hq.stop(self.sleep)
            self._silent = 0

    async def stop_all(self) -> None:
        """The scripts first, HQ last."""
        for name in sorted(self.children, key=lambda n: n == "hq"):
            await self.children[name].stop(self.sleep)
        self.record.processes.clear()

    async def _end_orphans(self) -> None:
        for name, started in sorted(self.record.processes.items(), key=lambda p: p[0] == "hq"):
            if await end_orphan(started.pid, started.argv, self.sleep):
                log.warning("ended the %s an earlier supervisor left running (pid %s)", name, started.pid)
        self.record.processes.clear()
