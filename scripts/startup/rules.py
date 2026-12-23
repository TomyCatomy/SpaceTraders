"""From the rules a phase wants to the automation commands that make the dispatcher's stored rules so."""
from typing import Any

from scripts.startup.actions import Action
from scripts.startup.api import AddRule, DeleteRule, OrderRules, Policy, Rule, SetAutomation, UpdateRule


def _body(rule: Rule) -> dict[str, Any]:
    return rule.model_dump(mode="json", exclude={"id"})


def _changes(rule: Rule) -> dict[str, Any]:
    """What an update sends: HQ's rule patch takes no `when` (every rule's is "idle") and refuses unknown fields."""
    return {k: v for k, v in _body(rule).items() if k != "when"}


def rule_commands(wanted: Policy, current: dict) -> list[tuple[str, str, Any]]:
    """
    (key, text, command) steps. A wanted rule that equals a stored one (ids aside: the rules a run stored before step 8
    have ids `r1`, `r2`, ...) keeps it, so a resumed run changes nothing; else the stored rule with its id is updated,
    else it is added; stored rules nobody wants are deleted, then the order is set. Adds come first, so the ships
    are never without the rules that stay.
    """
    stored = Policy.model_validate(current)
    free, ids, steps = list(stored.rules), [], []
    order = [r.id for r in stored.rules]  # what the stored order becomes after the steps
    for position, rule in enumerate(wanted.rules):
        same = next((r for r in free if _body(r) == _body(rule)), None)
        if same is None:
            same = next((r for r in free if r.id == rule.id), None)
            steps.append(_change(rule, same, position))
            if same is None:
                order.insert(min(position, len(order)), rule.id)
        free = [r for r in free if r is not same]
        ids.append(same.id if same is not None else rule.id)
    steps += [(f"policy:delete:{r.id}", f"delete rule {r.id} ({_what(r)})", DeleteRule(rule_id=r.id)) for r in free]
    if [i for i in order if i not in {r.id for r in free}] != ids:
        steps.append(("policy:order", f"order the rules {ids}", OrderRules(ids=ids)))
    if stored.rescan_seconds != wanted.rescan_seconds:
        steps.append(("policy:rescan", f"rescan every {wanted.rescan_seconds} s",
                      SetAutomation(changes={"rescan_seconds": wanted.rescan_seconds})))
    return steps


def _change(rule: Rule, old: Rule | None, position: int) -> tuple[str, str, Any]:
    if old is not None:
        return (f"policy:update:{rule.id}", f"change rule {rule.id} to {_what(rule)}",
                UpdateRule(rule_id=rule.id, changes=_changes(rule)))
    return (f"policy:add:{rule.id}", f"add rule {rule.id}: {_what(rule)}",
            AddRule(rule=rule.model_dump(mode="json"), position=position))


def _what(rule: Rule) -> str:
    return f"{rule.job} {rule.roles or rule.frames or rule.ships or ''}".strip()


def rule_actions(wanted: Policy, current: dict) -> list[Action]:
    return [Action(key, text, command) for key, text, command in rule_commands(wanted, current)]
