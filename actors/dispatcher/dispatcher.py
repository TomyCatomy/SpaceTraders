"""Dispatcher: the long-running object implementing DispatcherControl."""
from typing import Any

from pydantic import ValidationError

from actors.dispatcher.assign import log
from actors.dispatcher.policy import DispatcherPolicy, DispatcherState
from actors.jobs import JOBS, JobRegistry
from runtime.control import CommandResult, Conflict, ErrorKind, SetPolicy, StartActor, SupervisorControl
from runtime.leases import ship_lease
from runtime.state import BaseState, Status
from runtime.supervisor import Supervisor


class Dispatcher(SupervisorControl):
    """
    The long-running dispatcher a front end holds and calls (`DispatcherControl`):

        async with Supervisor(StepContext(api, clock), store) as supervisor:
            dispatcher = Dispatcher(supervisor)
            await dispatcher.start()          # resumes every stored actor, then finds or starts the dispatcher actor
            ...                               # hand `dispatcher` to the front end
            await dispatcher.execute(parse_command(json))

    `policy` is used only when no dispatcher actor is stored yet; afterwards the stored policy wins (SetPolicy).
    """

    def __init__(self, supervisor: Supervisor, policy: DispatcherPolicy | None = None,
                 jobs: JobRegistry = JOBS):
        super().__init__(supervisor)
        self._initial_policy = policy or DispatcherPolicy()
        self._jobs = jobs
        self.actor_id: str | None = None

    async def start(self) -> str:
        """Resume the stored actors and start (or find) the dispatcher actor. Returns its actor_id."""
        supervisor = self._supervisor
        supervisor.resume_all()
        stored = [s for s in supervisor.store.load(Status.RUNNING) if isinstance(s, DispatcherState)]
        if stored:
            self.actor_id = stored[-1].actor_id  # the most recently saved, if there are several (there should not)
            for extra in stored[:-1]:
                log.warning("cancelling extra dispatcher actor %s", extra.actor_id)
                await supervisor.cancel(extra.actor_id)
        else:
            self._initial_policy.check_jobs(self._jobs)
            state = DispatcherState(policy=self._initial_policy)
            supervisor.add(state)
            self.actor_id = state.actor_id
        supervisor.add_finish_listener(self._on_finish)
        return self.actor_id

    def _on_finish(self, state: BaseState) -> None:
        if state.actor_id != self.actor_id and state.tree_claims():  # it held a ship, which may now be idle
            self._supervisor.nudge(self.actor_id)

    def rescan(self) -> None:
        """Scan the ships now (e.g. after buying one), instead of at the next event or rescan time."""
        self._supervisor.nudge(self.actor_id)

    # --- DispatcherControl ---

    async def execute(self, command) -> CommandResult:
        if self.actor_id is None:
            return CommandResult(ok=False, error="the dispatcher has not been started",
                                 error_kind=ErrorKind.UNAVAILABLE)
        if isinstance(command, SetPolicy):
            return await self._set_policy(command)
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

        def apply(state: BaseState) -> None:
            if isinstance(state, DispatcherState) and not state.finished:
                state.policy = policy
                state.held = []  # a new policy restates intent: cancelled ships may be assigned again

        state = await self._supervisor.update(self.actor_id, apply)
        self._supervisor.nudge(self.actor_id)
        return CommandResult(ok=True, actor_id=self.actor_id, actor_ids=[self.actor_id],
                             state=state.model_dump(mode="json"))

    def policy(self) -> dict[str, Any]:
        return self._dispatcher_state().policy.model_dump(mode="json")

    def ships(self) -> list[dict[str, Any]]:
        """Every ship as of the last scan, with who holds it and what the dispatcher knows about it."""
        state = self._dispatcher_state()
        holders = self._supervisor.leases.snapshot()
        out = []
        for symbol, ship in sorted(state.ships.items()):
            assignment = state.assignments.get(symbol)
            out.append({**ship.model_dump(mode="json"),
                        "held_by": holders.get(ship_lease(symbol), []),
                        "assignment": assignment.model_dump(mode="json") if assignment else None,
                        "reserved": symbol in state.policy.reserved,
                        "held": symbol in state.held,
                        "job_failures": state.job_failures.get(symbol, 0),
                        "retry_after": state.retry_after[symbol].isoformat() if symbol in state.retry_after
                        else None,
                        "last_outcome": state.last_outcome.get(symbol)})
        return out

    def jobs(self) -> list[dict[str, str]]:
        return self._jobs.describe()

    def _dispatcher_state(self) -> DispatcherState:
        state = self._supervisor.get(self.actor_id) if self.actor_id else None
        if not isinstance(state, DispatcherState):
            raise RuntimeError("the dispatcher has not been started")
        return state
