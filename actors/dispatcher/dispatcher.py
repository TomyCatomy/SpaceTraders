"""Dispatcher: the long-running object implementing DispatcherControl."""

from actors.dispatcher.assign import log
from actors.dispatcher.automation import _Automation
from actors.dispatcher.fleet import _FleetViews
from actors.dispatcher.operations import _OperationViews
from actors.dispatcher.policy import DispatcherPolicy, DispatcherState
from actors.dispatcher.preview import _Preview
from actors.dispatcher.refusals import _Refusals
from actors.dispatcher.stalled import _StalledViews
from actors.dispatcher.start import _Starting
from actors.jobs import JOBS, JobRegistry
from actors.operations import check_limits
from actors.outcomes import OutcomeLogger
from runtime.cache import SHIPS_LIST_KEY
from runtime.control import (
    ALLOCATION_COMMANDS,
    AUTOMATION_COMMANDS,
    BUY_COMMANDS,
    EXTRACTION_COMMANDS,
    OPERATION_COMMANDS,
    CommandResult,
    Conflict,
    ErrorKind,
    StartActor,
    SupervisorControl,
    failure,
)
from runtime.state import BaseState, Status
from runtime.supervisor import Supervisor


class Dispatcher(_Preview, _Automation, _Refusals, _Starting, _StalledViews, _OperationViews, _FleetViews,
                 SupervisorControl):
    """
    The long-running dispatcher a front end holds and calls (`DispatcherControl`):

        async with Supervisor(StepContext(api, clock), store) as supervisor:
            dispatcher = Dispatcher(supervisor)
            await dispatcher.start()          # resumes every stored actor, then finds or starts the dispatcher actor
            ...                               # hand `dispatcher` to the front end
            await dispatcher.execute(parse_command(json))

    `policy` is used only when no dispatcher actor is stored yet; afterwards the stored policy wins (the rule
    routes edit it).
    """

    def __init__(self, supervisor: Supervisor, policy: DispatcherPolicy | None = None, jobs: JobRegistry = JOBS):
        super().__init__(supervisor)
        self._initial_policy = policy or DispatcherPolicy()
        self._jobs = jobs
        self.actor_id: str | None = None
        self._init_manual()
        self._init_waiting()
        self._init_lending()
        self._init_handovers()
        self._init_operations()
        self._outcomes = OutcomeLogger(supervisor)

    async def start(self) -> str:
        """Resume the stored actors and start (or find) the dispatcher actor. Returns its actor_id."""
        self._forget_fleet()  # ships may have changed while nothing ran: the first scan asks the API
        self._supervisor.resume_all()
        stored = [s for s in self._supervisor.store.load(Status.RUNNING) if isinstance(s, DispatcherState)]
        self.actor_id = await self._adopt(stored) if stored else self._create()
        self._supervisor.add_finish_listener(self._on_finish)
        self._start_lending()
        self._outcomes.start()
        self._in_background(self._recover())
        return self.actor_id

    async def _recover(self) -> None:
        """Once, at start: settle the handovers, then the pending starts a crash left without orders."""
        await self._settle_handovers()
        await self._recover_starts()

    async def _adopt(self, stored: list[DispatcherState]) -> str:
        """The most recently saved dispatcher actor; any others (there should be none) are cancelled."""
        for extra in stored[:-1]:
            log.warning("cancelling extra dispatcher actor %s", extra.actor_id)
            await self._supervisor.cancel(extra.actor_id)
        return stored[-1].actor_id

    def _create(self) -> str:
        self._initial_policy.check_jobs(self._jobs)
        state = DispatcherState(policy=self._initial_policy)
        self._supervisor.add(state)
        return state.actor_id

    def _on_finish(self, state: BaseState) -> None:
        self._note_ended(state)
        self._on_buyer_finished(state)  # first: its ships are held before the nudge below wakes the dispatcher
        self._expire_pending(state)
        if state.actor_id != self.actor_id and state.tree_claims():  # it held a ship, which may now be idle
            self._supervisor.nudge(self.actor_id)
        self._on_borrower_finished(state)

    def rescan(self, fresh: bool = True) -> None:
        """Scan the ships now (e.g. after buying one), instead of at the next event or rescan. `fresh` reads them
        from the API; without it a recent cached list will do (`fleet_max_age_seconds`)."""
        if fresh:
            self._forget_fleet()
        self._supervisor.nudge(self.actor_id)

    def _forget_fleet(self) -> None:
        if (invalidate := getattr(self._supervisor.ctx.cache, "invalidate_list", None)) is not None:
            invalidate(SHIPS_LIST_KEY)

    # --- DispatcherControl ---

    async def execute(self, command) -> CommandResult:
        if self.actor_id is None:
            return failure("the dispatcher has not been started", ErrorKind.UNAVAILABLE, code="dispatcher_not_started")
        if isinstance(command, AUTOMATION_COMMANDS):
            return await self._automate(command)
        if isinstance(command, ALLOCATION_COMMANDS + EXTRACTION_COMMANDS + OPERATION_COMMANDS):
            return await self._allocate(command)
        if isinstance(command, BUY_COMMANDS):
            return await self._order(command)
        return self._refuse_cancel(command) or await super().execute(command)

    def _check_start(self, command: StartActor, state: BaseState) -> None:
        super()._check_start(command, state)
        if isinstance(state, DispatcherState):
            raise Conflict("the dispatcher is already running", "dispatcher_running")
        check_limits(state, self._supervisor.running(), None, getattr(self._supervisor.ctx.cache, "reader", None))

    def _dispatcher_state(self) -> DispatcherState:
        state = self._supervisor.get(self.actor_id) if self.actor_id else None
        if not isinstance(state, DispatcherState):
            raise RuntimeError("the dispatcher has not been started")
        return state
