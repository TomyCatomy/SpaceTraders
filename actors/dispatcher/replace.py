"""`assign_job` with `replace`: cancel the single-ship actor holding the ship, then start the new job (one command)."""
import asyncio
import logging

from actors.dispatcher.handover import _FAILURES
from actors.dispatcher.holds import _assigned
from actors.dispatcher.orders import _Orders
from actors.dispatcher.policy import DispatcherState, Replacement
from actors.dispatcher.replaceable import replaceable
from actors.multi_ship import AllocationError, ShipLeased
from runtime.control import AssignJob, CommandResult
from runtime.events import EventType
from runtime.leases import LeaseConflict
from runtime.state import BaseState

log = logging.getLogger(__name__)


class _Replacing(_Orders):
    """
    Dispatcher layer: `AssignJob(replace=True)`. The job is built first, as a check (nothing changes if it fails or
    the holder is not replaceable). Then: (1) a `Replacement` is recorded and the ship held, so the dispatcher never
    assigns it; (2) the holder is cancelled (its lease is released once it has stopped); (3) the job is built again,
    for the ship as it is now, and stored on the record; (4) it is started, recorded as an assignment, the hold lifted
    and the record dropped, in one change. Each part is idempotent, so a restart completes every record it finds
    (`_settle_replacements`). If the job cannot be built or started after the cancel, the ship stays held.
    """

    def _init_replacing(self) -> None:
        self._replace_lock = asyncio.Lock()

    async def _assign_job(self, command: AssignJob) -> CommandResult:
        if not command.replace:
            return await super()._assign_job(command)
        ship = self._known([command.ship])[command.ship]
        old = replaceable(self._supervisor, self._dispatcher_state(), command.ship)
        if old is None:
            return await super()._assign_job(command)
        self._build_job(command, ship)  # a check: nothing is cancelled for a job that cannot start
        record = Replacement(cancel=old, job=command.job, params=command.params)
        await self._change_dispatcher(lambda d: _record(d, command.ship, record))
        try:
            job = await self._complete_replacement(command.ship)
        except _FAILURES as error:  # cancelled, but the job could not start: the ship stays held
            return CommandResult(ok=False, error=f"{type(error).__name__}: {error} ({command.ship} is held)",
                                 error_kind=self._error_kind(error, command), ships=[command.ship], cancelled=[old])
        return self._done([command.ship], job.actor_id, job).model_copy(update={"cancelled": [old]})

    async def _complete_replacement(self, ship: str) -> BaseState:
        async with self._replace_lock:
            record = self._dispatcher_state().replacements.get(ship)
            if record is None:
                raise AllocationError(f"the replacement for {ship} is no longer pending")
            old = self._supervisor.get(record.cancel)
            if old is not None and not old.finished:
                await self._supervisor.cancel(record.cancel)
            try:
                return await self._start_replacement(ship, record)
            except _FAILURES:
                await self._change_dispatcher(lambda d: d.replacements.pop(ship, None))  # the ship stays held
                raise

    async def _start_replacement(self, ship: str, record: Replacement) -> BaseState:
        job = await self._replacement_job(ship, record)
        if self._supervisor.get(job.actor_id) is None:  # else started before a crash
            try:
                self._supervisor.add(job)
            except LeaseConflict as error:
                raise ShipLeased(str(error)) from error
        assign = AssignJob(ship=ship, job=record.job)
        await self._supervisor.update(self.actor_id, _assigned(assign, job, self._supervisor.ctx.clock.now()))
        self._supervisor.emit(EventType.JOB_STARTED, self._dispatcher_state(), detail={
            "ship": ship, "job": record.job, "job_actor_id": job.actor_id, "job_kind": job.kind, "manual": True,
            "replaced": record.cancel})
        return job

    async def _replacement_job(self, ship: str, record: Replacement) -> BaseState:
        """The job stored on the record, else built now (the old actor has stopped) and stored first."""
        if record.job_state is not None:
            return record.job_state
        job = self._build_job(AssignJob(ship=ship, job=record.job, params=record.params), self._known([ship])[ship])
        await self._change_dispatcher(lambda d: _built(d, ship, job))
        return job

    async def _settle_replacements(self) -> None:
        """At start: complete every replacement a restart cut short."""
        for ship in list(self._dispatcher_state().replacements):
            try:
                await self._complete_replacement(ship)
            except _FAILURES as error:
                log.warning("replacing the job of %s failed after a restart (it stays held): %s", ship, error)


def _record(d: DispatcherState, ship: str, record: Replacement) -> None:
    d.replacements[ship] = record
    if ship not in d.held:
        d.held.append(ship)


def _built(d: DispatcherState, ship: str, job: BaseState) -> None:
    if ship in d.replacements:
        d.replacements[ship].job_state = job
