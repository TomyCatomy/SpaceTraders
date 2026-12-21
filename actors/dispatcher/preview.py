"""Dry runs of the rules on the current idle ships and targets (nothing is started, joined, bought or stored)."""
from collections.abc import Callable
from typing import Any

from actors.automation import Rule
from actors.dispatcher.choose import Decision, _idle, _unseen, decisions
from actors.dispatcher.fill import fill_target
from actors.dispatcher.policy import DispatcherState
from actors.jobs import JobContext
from runtime.supervisor import Supervisor


class _Preview:
    """Dispatcher layer: `preview(rule_id=None, draft=None, position=None)`. With a stored `rule_id` or a `draft` rule
    (as if inserted at `position`, default last) only the ships that rule would act on are listed."""
    _supervisor: Supervisor
    _dispatcher_state: Callable[[], DispatcherState]

    def preview(self, rule_id: str | None = None, draft: Rule | None = None, position: int | None = None
                ) -> dict[str, Any] | None:
        """Per idle ship `would`: start, join, hold, decline (a rule matched, none could act), no_match; plus the
        targets' fills. None for an unknown `rule_id`."""
        state = self._dispatcher_state()
        rules = list(state.policy.rules)
        if rule_id is not None and all(r.id != rule_id for r in rules):
            return None
        if draft is not None:
            rules.insert(len(rules) if position is None else position, draft)
            rule_id = draft.id
        trial = state.model_copy(update={"policy": state.policy.model_copy(update={"rules": rules})})
        ctx, now = self._supervisor.ctx, self._supervisor.ctx.clock.now()
        idle = _idle(trial, self._supervisor.leases.snapshot(), now, _unseen(trial, self._supervisor.running()))
        context = JobContext(now=now, cache=ctx.cache, leases=self._supervisor.leases.snapshot(), idle_ships=idle,
                             running_states=self._supervisor.running, refused=trial.refused)
        found = [_entry(d) for d in decisions(trial, self._supervisor, context)
                 if rule_id is None or d.rule == rule_id]
        return {"enabled": state.policy.enabled, "ships": found, "targets": self._fills(trial, idle, now, rule_id)}

    def _fills(self, state: DispatcherState, idle, now, rule_id: str | None) -> list[dict[str, Any]]:
        """What a scan would do for the targets now (the first shortfall it can fill); none for one rule's preview."""
        chosen = fill_target(state, self._supervisor, idle, now)
        if rule_id is not None or chosen is None:
            return []
        if chosen.join is not None:
            return [{"operation": chosen.target, "would": "join", "ship": chosen.join.ship, "role": chosen.join.role}]
        return [{"operation": chosen.target, "would": "buy", "ship": None, "role": chosen.state.then.role}]


def _entry(d: Decision) -> dict[str, Any]:
    chosen, entry = d.chosen, {"ship": d.ship, "would": d.would, "rule": d.rule}
    if chosen is not None and chosen.join is not None:
        entry |= {"operation": chosen.join.operation, "role": chosen.join.role}
    if chosen is not None and chosen.job is not None:
        entry |= {"job": chosen.job}
    return entry
