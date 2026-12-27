"""`Orchestrator`: the phases, each a child process (or the handover), until the reset."""
import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime

from scripts.common.api import HqClient, HqUnavailable
from scripts.common.progress import save_record
from scripts.supervise import plan
from scripts.supervise.handover import hand_over
from scripts.supervise.health import answers
from scripts.supervise.keeper import Keeper
from scripts.supervise.process import Spawn, spawn
from scripts.supervise.record import Phase, Started, SuperviseRecord

log = logging.getLogger("supervise")
TICK = 5.0


class Orchestrator(Keeper):
    def __init__(self, options: plan.Options, record: SuperviseRecord, now: Callable[[], datetime],
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, start: Spawn = spawn,
                 healthy: Callable[[str], Awaitable[bool]] = answers,
                 handover: Callable[[HqClient], Awaitable[list[str]]] = hand_over):
        super().__init__(options, record, now, sleep, start, healthy)
        self.handover = handover

    async def run(self) -> None:
        """Until the reset. Stopping it (or an error) ends the children."""
        await self._end_orphans()
        try:
            while self.record.phase is not Phase.DONE:
                await self.step()
                await self.sleep(TICK)
        finally:
            await self.stop_all()
            self.save()

    async def step(self) -> None:
        if self.record.reset_at is not None and self.now() >= self.record.reset_at:
            await self._enter(Phase.DONE, "the server has reset")
        elif self.record.phase is Phase.REGISTER:
            await self._register()
        else:
            await self.keep_hq()
            await self._phase()
        self.save()

    async def _register(self) -> None:
        child = self.child("register", plan.register_argv(self.o))
        if self.ran(child) == 0:
            await self._enter(Phase.STARTUP, "registered")

    async def _phase(self) -> None:
        phase = self.record.phase
        if phase is Phase.STARTUP:
            child = self.child("startup", plan.startup_argv(self.o))
            if self.ran(child) == 0:
                await self._enter(Phase.HANDOVER, "the gate is complete")
        elif phase is Phase.HANDOVER:
            await self._hand_over()
        elif phase is Phase.EXPAND:
            self.ran(self.child("expand", plan.expand_argv(self.o)))

    async def _hand_over(self) -> None:
        if not await self.healthy(self.o.hq_url):
            return
        hq = HqClient(self.o.hq_url)
        try:
            await self.handover(hq)
        except HqUnavailable as error:
            log.warning("handover: %s; again shortly", error)
            return
        finally:
            await hq.close()
        await self._enter(Phase.EXPAND, "handed over")

    async def _enter(self, phase: Phase, why: str) -> None:
        log.info("%s -> %s: %s", self.record.phase, phase, why)
        self.record.phase = phase
        self.record.reach(phase, self.now())

    def save(self) -> None:
        for name, child in self.children.items():
            if child.handle is not None:
                self.record.processes[name] = Started(pid=child.handle.pid, argv=child.argv)
            else:
                self.record.processes.pop(name, None)
        save_record(self.record, self.o.path("supervise.json"))
