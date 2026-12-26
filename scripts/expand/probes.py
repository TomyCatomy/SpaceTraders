"""Home's probes, once the gate is complete: the gate makers' watches end, and the probes home scouting does not
need join the exploration, which sends each where one is missing (`actors/explore/needs.py`)."""
from scripts.common.actions import Action
from scripts.common.api import DeleteRule, MoveMembers, Policy, StopOperation
from scripts.expand.hq import ExpandHq, Operation
from scripts.expand.look import ENDED, Look

WATCH = "startup-watch-"  # the startup run's probe at a gate maker's market (`scripts/startup/policy.py`)
REFRESH = 1800.0  # how old home's prices may get (home is traded: fresher than explore's `reread_age`)


async def home_probes(hq: ExpandHq, look: Look) -> list[Action]:
    if not look.gate_complete or look.running is None or look.running.status in ("starting", "paused"):
        return []
    watches = await _end_watches(hq)
    return watches or await _spare_scouts(hq, look)


async def _end_watches(hq: ExpandHq) -> list[Action]:
    """The gate is built: its makers are watched for nothing. The rules go first, so no probe is sent back."""
    policy = Policy.model_validate((await hq.observation()).policy)
    rules = [r for r in policy.rules if r.id.startswith(WATCH)]
    actions = [Action(f"rule:{r.id}", f"the gate is complete: delete rule {r.id}", DeleteRule(rule_id=r.id))
               for r in rules]
    markets = {r.params.get("waypoint") for r in rules} | {r.id.removeprefix(WATCH) for r in rules}
    for op in await hq.operations_of("station") if rules else []:
        if op.status not in ENDED and (await hq.operation_params(op.id)).get("waypoint") in markets:
            actions.append(Action(f"watch:{op.id}", f"release the probe of watch {op.id}",
                                  StopOperation(operation_id=op.id, release=True)))
    return actions


async def _spare_scouts(hq: ExpandHq, look: Look) -> list[Action]:
    """Home scouting beyond the fewest probes that keep home's markets fresh goes to the exploration."""
    pools = [op for op in await hq.operations_of("scout") if op.status not in ENDED]
    scouts = [(op, m.ship) for op in pools for m in op.ships if _at_home(look, m.ship)]
    if len(scouts) < 2:
        return []
    plan = await hq.scout_plan(look.system, REFRESH, 1, 20)
    spare = scouts[max(1, plan.probes):]
    return [_move(look.running, op, [ship for o, ship in spare if o.id == op.id])
            for op in pools if any(o.id == op.id for o, _ in spare)]


def _at_home(look: Look, ship: str) -> bool:
    return any(s.symbol == ship and s.system == look.system for s in look.ships)


def _move(explore: Operation, pool: Operation, ships: list[str]) -> Action:
    return Action(f"probes:{pool.id}", f"home scouting needs fewer probes: {', '.join(ships)} to the exploration",
                  MoveMembers(operation_id=pool.id, to=explore.id, ships=ships))
