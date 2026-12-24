"""The automation commands and views: the policy's rules edited one by one, over the dispatcher's stored policy."""
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from actors.automation import Rule
from actors.dispatcher.policy import DispatcherPolicy, DispatcherState
from actors.jobs import JobRegistry
from runtime.control import (
    AddRule,
    CommandResult,
    DeleteRule,
    ErrorKind,
    OrderRules,
    SetAutomation,
    UpdateRule,
    failure,
    request,
)
from runtime.state import BaseState
from runtime.supervisor import Supervisor

AUTOMATION_FIELDS = frozenset({"enabled", "rescan_seconds", "fleet_max_age_seconds"})


class UnknownRule(LookupError):
    code = "unknown_rule"


class _Automation:
    """Dispatcher layer: `_automate(command)` (AddRule, UpdateRule, DeleteRule, OrderRules, SetAutomation) and the
    views `rules()`, `rule(id)`, `automation()`. Every command is one stored change of the policy, checked as a
    whole first (`bad_rule` 422), then the dispatcher rescans at once."""
    _supervisor: Supervisor
    _jobs: JobRegistry
    actor_id: str | None
    _dispatcher_state: Callable[[], DispatcherState]

    async def _automate(self, command) -> CommandResult:
        edits = {"add_rule": self._add_rule, "update_rule": self._update_rule, "delete_rule": self._delete_rule,
                 "order_rules": self._order_rules, "set_automation": self._set_automation}
        try:
            changed = await self._edit_policy(edits[command.type](command))
        except UnknownRule as error:
            return failure(error, ErrorKind.NOT_FOUND, actor_id=self.actor_id, fix=[request(
                "list the rules", "GET", "/automation/rules")])
        except (ValidationError, ValueError) as error:
            return failure(error, ErrorKind.INVALID, code="bad_rule", actor_id=self.actor_id)
        return CommandResult(ok=True, actor_id=self.actor_id, actor_ids=[self.actor_id],
                             state={"rule": _rule_of(changed, command), "automation": self.automation()})

    async def _edit_policy(self, edit: Callable[[DispatcherPolicy], None]) -> DispatcherPolicy:
        """Apply `edit` to a copy of the stored policy, validate the result, store it; nothing changes on a refusal."""
        def apply(state: BaseState) -> None:
            if isinstance(state, DispatcherState) and not state.finished:
                policy = DispatcherPolicy.model_validate(state.policy.model_dump(mode="json"))
                edit(policy)
                policy = DispatcherPolicy.model_validate(policy.model_dump(mode="json"))
                policy.check_jobs(self._jobs)
                state.policy = policy
        state = await self._supervisor.update(self.actor_id, apply)
        self._supervisor.nudge(self.actor_id)
        return state.policy

    def _add_rule(self, command: AddRule) -> Callable[[DispatcherPolicy], None]:
        rule = Rule.model_validate({**command.rule, "id": command.rule.get("id") or uuid4().hex[:8]})

        def edit(policy: DispatcherPolicy) -> None:
            at = len(policy.rules) if command.position is None else min(command.position, len(policy.rules))
            policy.rules.insert(at, rule)
        return edit

    def _update_rule(self, command: UpdateRule) -> Callable[[DispatcherPolicy], None]:
        def edit(policy: DispatcherPolicy) -> None:
            at = _index(policy, command.rule_id)
            if command.changes.get("id", command.rule_id) != command.rule_id:
                raise ValueError("a rule's id cannot change")
            policy.rules[at] = Rule.model_validate({**policy.rules[at].model_dump(mode="json"), **command.changes})
        return edit

    def _delete_rule(self, command: DeleteRule) -> Callable[[DispatcherPolicy], None]:
        return lambda policy: policy.rules.pop(_index(policy, command.rule_id))

    def _order_rules(self, command: OrderRules) -> Callable[[DispatcherPolicy], None]:
        def edit(policy: DispatcherPolicy) -> None:
            if sorted(command.ids) != sorted(r.id for r in policy.rules):
                raise ValueError("`ids` must list every rule id exactly once")
            policy.rules.sort(key=lambda r: command.ids.index(r.id))
        return edit

    def _set_automation(self, command: SetAutomation) -> Callable[[DispatcherPolicy], None]:
        if unknown := sorted(set(command.changes) - AUTOMATION_FIELDS):
            raise ValueError(f"cannot change {unknown}: only {sorted(AUTOMATION_FIELDS)}")
        return lambda policy: [setattr(policy, k, v) for k, v in command.changes.items()]

    def automation(self) -> dict[str, Any]:
        policy = self._dispatcher_state().policy
        return {"enabled": policy.enabled, "rescan_seconds": policy.rescan_seconds,
                "fleet_max_age_seconds": policy.fleet_max_age_seconds, "rules": len(policy.rules)}

    def rules(self) -> list[dict[str, Any]]:
        state = self._dispatcher_state()
        return [self._rule_view(state, rule) for rule in state.policy.rules]

    def rule(self, rule_id: str) -> dict[str, Any] | None:
        return next((r for r in self.rules() if r["id"] == rule_id), None)

    def _rule_view(self, state: DispatcherState, rule: Rule) -> dict[str, Any]:
        """The rule with what it started: operations (running, and in all within the records kept)."""
        made = [r for r in state.operations.values() if r.origin.rule_id == rule.id]
        return {**rule.model_dump(mode="json"), "started": len(made), "running": sum(not r.finished for r in made)}


def _index(policy: DispatcherPolicy, rule_id: str) -> int:
    try:
        return next(i for i, r in enumerate(policy.rules) if r.id == rule_id)
    except StopIteration:
        raise UnknownRule(f"unknown rule {rule_id}") from None


def _rule_of(policy: DispatcherPolicy, command) -> dict[str, Any] | None:
    """The rule the command is about, as stored (None for a deletion, a reorder or `SetAutomation`)."""
    wanted = getattr(command, "rule_id", None) or getattr(command, "rule", {}).get("id")
    found = next((r for r in policy.rules if r.id == wanted), None) if command.type != "delete_rule" else None
    if found is None and command.type == "add_rule":
        found = policy.rules[command.position if command.position is not None and command.position < len(policy.rules)
                             else -1]
    return found.model_dump(mode="json") if found is not None else None
