"""The contract task, the last thing shuttle selling ends: which ships do it, and ending it (its rules and
operations; ended again each tick until gone)."""
from scripts.common.actions import Action
from scripts.common.api import DeleteRule, Policy, StopOperation
from scripts.expand.hq import ExpandHq
from scripts.expand.look import ENDED


async def contract_ships(hq: ExpandHq) -> set[str]:
    ships = {m.ship for op in await hq.operations_of("contract") if op.status not in ENDED for m in op.ships}
    view = await hq.observation()
    return ships | {a.ship for a in view.actors if a.kind == "contract_plan" and a.ship}


async def contract_task(hq: ExpandHq) -> list[Action]:
    """The actions that end it (empty: nothing of it is left)."""
    rules = Policy.model_validate((await hq.observation()).policy).rules
    actions = [Action(f"rule:{r.id}", f"delete rule {r.id}: contracts are over", DeleteRule(rule_id=r.id))
               for r in rules if r.job == "contract"]
    return actions + [Action(f"stop:{op.id}", f"stop the contract operation {op.id}",
                             StopOperation(operation_id=op.id, release=True))
                      for op in await hq.operations_of("contract") if op.status not in ENDED]
