"""Dispatcher: the long-running object implementing DispatcherControl."""
from typing import Any, Callable

from pydantic import ValidationError

from actors.dispatcher.assign import log
from actors.dispatcher.fleet import _FleetViews
from actors.dispatcher.operations import _OperationViews
from actors.dispatcher.policy import DispatcherPolicy, DispatcherState
from actors.dispatcher.pool_views import _ship_entry
from actors.dispatcher.replace import _Replacing
from actors.dispatcher.stalled import _StalledViews
from actors.jobs import JOBS, JobRegistry
from runtime.control import (
    ALLOCATION_COMMANDS,
    BUY_COMMANDS,
    EXTRACTION_COMMANDS,
    CommandResult,
    Conflict,
    ErrorKind,
    SetPolicy,
    StartActor,
    SupervisorControl,
)
from runtime.state import BaseState, Status
from runtime.supervisor import Supervisor


class Dispatcher(_Replacing, _StalledViews, _OperationViews, _FleetViews, SupervisorControl):
    """
    The long-running dispatcher a front end holds and calls (`DispatcherControl`):

        async with Supervisor(StepContext(api, clock), store) as supervisor:
            dispatcher = Dispatcher(supervisor)
            await dispatcher.start()          # resumes every stored actor, then finds or starts the dispatcher actor
            ...                               # hand `dispatcher` to the front end
            await dispatcher.execute(parse_command(json))

    `policy` is used only when no dispatcher actor is stored yet; afterwards the stored policy wins (SetPolicy).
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
        self._init_replacing()
        self._init_operations()

    async def start(self) -> str:
        """Resume the stored actors and start (or find) the dispatcher actor. Returns its actor_id."""
        self._supervisor.resume_all()
        stored = [s for s in self._supervisor.store.load(Status.RUNNING) if isinstance(s, DispatcherState)]
        self.actor_id = await self._adopt(stored) if stored else self._create()
        self._supervisor.add_finish_listener(self._on_finish)
        self._start_lending()
        self._in_background(self._settle_handovers())
        self._in_background(self._settle_replacements())
        return self.actor_id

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
        if state.actor_id != self.actor_id and state.tree_claims():  # it held a ship, which may now be idle
            self._supervisor.nudge(self.actor_id)
        self._on_borrower_finished(state)

    def rescan(self) -> None:
        """Scan the ships now (e.g. after buying one), instead of at the next event or rescan."""
        self._supervisor.nudge(self.actor_id)

    # --- DispatcherControl ---

    async def execute(self, command) -> CommandResult:
        if self.actor_id is None:
            return CommandResult(ok=False, error="the dispatcher has not been started",
                                 error_kind=ErrorKind.UNAVAILABLE)
        if isinstance(command, SetPolicy):
            return await self._set_policy(command)
        if isinstance(command, ALLOCATION_COMMANDS + EXTRACTION_COMMANDS):
            return await self._allocate(command)
        if isinstance(command, BUY_COMMANDS):
            return await self._order(command)
        if getattr(command, "actor_id", None) == self.actor_id and command.type == "cancel":
            return CommandResult(ok=False, actor_id=self.actor_id,
                                 error="the dispatcher cannot be cancelled; pause it or disable its policy",
                                 error_kind=ErrorKind.CONFLICT)
        return await super().execute(command)

    def _check_start(self, command: StartActor, state: BaseState) -> None:
        super()._check_start(command, state)
        if isinstance(state, DispatcherState):
            raise Conflict("the dispatcher is already running")

    async def _set_policy(self, command: SetPolicy) -> CommandResult:
        try:
            policy = DispatcherPolicy.model_validate(command.policy)
            policy.check_jobs(self._jobs)
        except (ValidationError, ValueError) as error:
            return CommandResult(ok=False, actor_id=self.actor_id, error=f"{type(error).__name__}: {error}",
                                 error_kind=ErrorKind.INVALID)
        state = await self._supervisor.update(self.actor_id, _policy_change(policy))
        self._supervisor.nudge(self.actor_id)
        return CommandResult(ok=True, actor_id=self.actor_id, actor_ids=[self.actor_id],
                             state=state.model_dump(mode="json"))

    def policy(self) -> dict[str, Any]:
        return self._dispatcher_state().policy.model_dump(mode="json")

    def ships(self) -> list[dict[str, Any]]:
        """Every ship as of the last scan, with who holds it and what the dispatcher knows about it."""
        state = self._dispatcher_state()
        holders = self._supervisor.leases.snapshot()
        return [_ship_entry(state, holders, symbol, ship) for symbol, ship in sorted(state.ships.items())]

    def jobs(self) -> list[dict[str, str]]:
        return self._jobs.describe()

    def _dispatcher_state(self) -> DispatcherState:
        state = self._supervisor.get(self.actor_id) if self.actor_id else None
        if not isinstance(state, DispatcherState):
            raise RuntimeError("the dispatcher has not been started")
        return state


def _policy_change(policy: DispatcherPolicy) -> Callable[[BaseState], None]:
    def apply(state: BaseState) -> None:
        if isinstance(state, DispatcherState) and not state.finished:
            state.policy = policy
            # A new policy restates intent: cancelled ships may be assigned again; handed-over / replaced ones stay.
            state.held = [ship for ship in state.held if ship in state.handovers or ship in state.replacements]
    return apply

