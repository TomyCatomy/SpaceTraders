"""The whole-policy commands (`SetPolicy`, the alias of the rule routes until step 9) and the policy and job views."""
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from actors.dispatcher.policy import DispatcherPolicy, DispatcherState
from actors.jobs import JobRegistry
from runtime.control import CommandResult, ErrorKind, SetPolicy, failure
from runtime.state import BaseState
from runtime.supervisor import Supervisor


class _Policy:
    """Dispatcher layer: `_set_policy` (replace the whole policy), `policy()` and `jobs()`."""
    _supervisor: Supervisor
    _jobs: JobRegistry
    actor_id: str | None
    _dispatcher_state: Callable[[], DispatcherState]

    async def _set_policy(self, command: SetPolicy) -> CommandResult:
        try:
            policy = DispatcherPolicy.model_validate(command.policy)
            policy.check_jobs(self._jobs)
        except (ValidationError, ValueError) as error:
            return failure(error, ErrorKind.INVALID, code="bad_policy", actor_id=self.actor_id)
        state = await self._supervisor.update(self.actor_id, _policy_change(policy))
        self._supervisor.nudge(self.actor_id)
        return CommandResult(ok=True, actor_id=self.actor_id, actor_ids=[self.actor_id],
                             state=state.model_dump(mode="json"))

    def policy(self) -> dict[str, Any]:
        return self._dispatcher_state().policy.model_dump(mode="json")

    def jobs(self) -> list[dict[str, str]]:
        return self._jobs.describe()


def _policy_change(policy: DispatcherPolicy) -> Callable[[BaseState], None]:
    def apply(state: BaseState) -> None:
        if isinstance(state, DispatcherState) and not state.finished:
            state.policy = policy
            # A new policy restates intent: cancelled ships may be assigned again; handed-over / replaced ones stay.
            state.held = [ship for ship in state.held if ship in state.handovers or ship in state.replacements]
    return apply

