"""With `route_trade` off: turn trading along trips off in what HQ already holds, the rules and the running
operations (trips then spend no requests on stops)."""
from scripts.common.actions import Action
from scripts.common.api import Policy, Rule, UpdateOperation, UpdateRule
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import ENDED

KINDS = ("contract", "extraction", "gate", "supply_market")  # the operation kinds with a `route_trade` param


async def trading_off(hq: ExpandHq, cfg: ExpandConfig) -> list[Action]:
    if cfg.route_trade:
        return []
    view = await hq.observation()
    found = [_rule(r) for r in Policy.model_validate(view.policy).rules if _trades(r)]
    for kind in KINDS:
        for op in await hq.operations_of(kind):
            if op.status not in ENDED and (await hq.operation_params(op.id)).get("route_trade"):
                command = UpdateOperation(operation_id=op.id, params={"route_trade": False})
                found.append(Action(f"route_trade:{op.id}", f"stop {op.id} trading along its trips", command))
    return found


def _starts(rule: Rule) -> list:
    return [start for start in (rule.do.start, rule.do.else_start) if start is not None]


def _trades(rule: Rule) -> bool:
    return any(start.params.get("route_trade") for start in _starts(rule))


def _rule(rule: Rule) -> Action:
    do = rule.do.model_copy(deep=True)
    for start in (do.start, do.else_start):
        if start is not None:
            start.params.pop("route_trade", None)
    command = UpdateRule(rule_id=rule.id, changes={"do": do.model_dump(mode="json", exclude_none=True)})
    return Action(f"route_trade:{rule.id}", f"rule {rule.id}: no trading along trips", command)
