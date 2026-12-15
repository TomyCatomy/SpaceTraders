"""Manual overrides on the dispatcher's own state: holding and releasing ships, and assigning a job by hand."""
from collections.abc import Callable

from actors.dispatcher.policy import Assignment, DispatcherState
from actors.dispatcher.receivers import check_then
from actors.jobs import JobContext, JobRegistry, ShipInfo
from actors.multi_ship import AllocationError, ShipLeased, UnknownShip
from actors.operations import Origin, note
from runtime.control import AssignJob, CommandResult
from runtime.events import EventType
from runtime.leases import LeaseConflict, ship_lease
from runtime.state import BaseState
from runtime.state.members import JobDeclined, UnknownKind
from runtime.supervisor import Supervisor


class _Holds:
    """Dispatcher layer: `held` changes and AssignJob. Needs `_supervisor`, `actor_id`, `_jobs`, `_dispatcher_state`."""
    _supervisor: Supervisor
    actor_id: str | None
    _jobs: JobRegistry
    _dispatcher_state: Callable[[], DispatcherState]

    def _known(self, ships: list[str]) -> dict[str, ShipInfo]:
        """The ships as of the last scan; UnknownShip if any is not in it."""
        fleet = self._dispatcher_state().ships
        unknown = [ship for ship in ships if ship not in fleet]
        if unknown:
            raise UnknownShip(f"no such ship(s) in the dispatcher's last scan: {unknown}")
        return {ship: fleet[ship] for ship in ships}

    async def _hold(self, ships: list[str]) -> list[str]:
        """Hold `ships`; returns those that were not held before (to undo with `_release`)."""
        added: list[str] = []

        def change(state: BaseState) -> None:
            if isinstance(state, DispatcherState):
                added[:] = [ship for ship in ships if ship not in state.held]
                state.held += added
        await self._supervisor.update(self.actor_id, change)
        return added

    async def _release(self, ships: list[str]) -> None:
        if not set(ships) & set(self._dispatcher_state().held):
            return

        def change(state: BaseState) -> None:
            if isinstance(state, DispatcherState):
                state.held = [ship for ship in state.held if ship not in ships]
        await self._supervisor.update(self.actor_id, change)
        self._supervisor.nudge(self.actor_id)  # released ships may get a job now

    async def _hold_ships(self, command) -> CommandResult:
        self._known(command.ships)
        await self._hold(command.ships)
        return self._done(command.ships)

    async def _release_ships(self, command) -> CommandResult:
        self._known(command.ships)
        await self._release(command.ships)
        return self._done(command.ships)

    async def _assign_job(self, command: AssignJob) -> CommandResult:
        ship = self._known([command.ship])[command.ship]
        job = self._build_job(command, ship)
        try:
            self._supervisor.add(job)
        except LeaseConflict as error:
            raise ShipLeased(str(error)) from error
        await self._supervisor.update(self.actor_id, _assigned(command, job, self._supervisor.ctx.clock.now()))
        detail = {"ship": command.ship, "job": command.job, "job_actor_id": job.actor_id, "job_kind": job.kind}
        self._supervisor.emit(EventType.JOB_STARTED, self._dispatcher_state(), detail={**detail, "manual": True})
        return self._done([command.ship], job.actor_id, job)

    def _build_job(self, command: AssignJob, ship: ShipInfo, context: JobContext | None = None) -> BaseState:
        if command.job not in self._jobs:
            raise UnknownKind(f"unknown job kind {command.job!r}")
        try:
            job = self._jobs.get(command.job).build(ship, command.params, context or self._job_context(ship))
        except Exception as error:  # noqa: BLE001 - a factory's error is a bad request here, reported as such
            raise AllocationError(f"job {command.job} failed to build: {type(error).__name__}: {error}") from error
        if job is None:
            raise JobDeclined(f"job {command.job} declined ship {ship.symbol} (nothing to do for it now)")
        if ship_lease(ship.symbol) not in job.tree_claims():
            raise AllocationError(f"job {command.job} built a {job.kind} that does not claim {ship.symbol}")
        for then in job.planned_handovers():
            check_then(then, self._supervisor, self._jobs, self._dispatcher_state().starts)
        return job

    def _job_context(self, ship: ShipInfo) -> JobContext:
        """What the dispatcher would give the factory, with this ship as the only idle one."""
        ctx = self._supervisor.ctx
        return JobContext(now=ctx.clock.now(), cache=ctx.cache, leases=self._supervisor.leases.snapshot(),
                          idle_ships={ship.symbol: ship}, running_states=self._supervisor.running)

    def _done(self, ships: list[str], actor_id: str | None = None, state: BaseState | None = None,
              finishing: list[str] | None = None) -> CommandResult:
        return CommandResult(ok=True, actor_id=actor_id, actor_ids=[actor_id] if actor_id else [], ships=ships,
                             finishing=finishing or [], state=state.model_dump(mode="json") if state else None)


def _assigned(command: AssignJob, job: BaseState, now, origin: Origin | None = None) -> Callable[[BaseState], None]:
    def change(state: BaseState) -> None:
        if isinstance(state, DispatcherState):
            state.assignments[command.ship] = Assignment(actor_id=job.actor_id, job=command.job, started_at=now)
            state.held = [ship for ship in state.held if ship != command.ship]
            state.retry_after.pop(command.ship, None)
            state.replacements.pop(command.ship, None)
            note(state.operations, job, now, origin=origin, job=command.job)
    return change
