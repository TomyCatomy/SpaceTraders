"""One scout operation per system: the probes of a run that started several (an older run, or a start race) are
moved into the oldest, and the emptied ones stopped, so the probes split the markets instead of overlapping."""
from actors.multi_ship import MultiShipState
from runtime.control import MoveMembers, StopOperation
from scripts.startup.actions import Action
from scripts.startup.observe import Observation


def scout_pools(obs: Observation) -> list[MultiShipState]:
    """The running scout operations (pools of scout probes), oldest first."""
    found = [s for s in obs.of_kind("multi_ship") if getattr(s.template, "kind", None) == "scout_probe"]
    started = {i: op.get("started_at") or "" for i, op in obs.operations.items()}
    return sorted(found, key=lambda s: (started.get(s.actor_id, ""), s.actor_id))


def consolidate_scouts(obs: Observation) -> list[Action]:
    """For each system with several scout operations: one move of a younger one's probes into the oldest (one
    operation per tick), and the stop of a younger one that has none left."""
    by_system: dict[str, list[MultiShipState]] = {}
    for pool in scout_pools(obs):
        by_system.setdefault(pool.template.system, []).append(pool)
    actions: list[Action] = []
    for pools in by_system.values():
        main, *others = pools
        actions += [_fold(main, other) for other in others if other.ships or not other.lent]
    return actions


def _fold(main: MultiShipState, other: MultiShipState) -> Action:
    if other.ships:
        return Action(f"scouts:move:{other.actor_id}",
                      f"scout operation {other.actor_id} moves its probes {other.ships} into {main.actor_id}: "
                      "one scout operation per system",
                      MoveMembers(operation_id=other.actor_id, to=main.actor_id, ships=list(other.ships)))
    return Action(f"scouts:stop:{other.actor_id}", f"stop the empty scout operation {other.actor_id}",
                  StopOperation(operation_id=other.actor_id))
