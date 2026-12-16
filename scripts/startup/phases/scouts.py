"""One scout operation per system: the probes of a run that started several (an older run, or a start race) are
moved into the oldest, and the emptied ones stopped, so the probes split the markets instead of overlapping. Bare
single-probe scout jobs are stopped and released: the `scout` rule joins them to the pool (or starts it), and a
restart between the stop and the join only leaves idle probes for that rule."""
from actors.multi_ship import MultiShipState
from actors.scout import ScoutProbeState
from runtime.control import MoveMembers, StopOperation
from scripts.startup.actions import Action
from scripts.startup.observe import Observation


def scout_pools(obs: Observation) -> list[MultiShipState]:
    """The running scout operations (pools of scout probes), oldest first."""
    found = [s for s in obs.of_kind("multi_ship") if getattr(s.template, "kind", None) == "scout_probe"
             and not s.finished]
    started = {i: op.get("started_at") or "" for i, op in obs.operations.items()}
    return sorted(found, key=lambda s: (started.get(s.actor_id, ""), s.actor_id))


def bare_scouts(obs: Observation) -> list[ScoutProbeState]:
    """Balanced scout jobs running on their own (what a rule started before scout operations were pools); a stopped one is gone."""
    return [s for s in obs.of_kind("scout_probe") if s.balanced and not s.finished]


def consolidate_scouts(obs: Observation) -> list[Action]:
    """For each system with several scout operations: one move of a younger one's probes into the oldest (one
    operation per tick), and the stop of a younger one that has none left."""
    by_system: dict[str, list[MultiShipState]] = {}
    for pool in scout_pools(obs):
        by_system.setdefault(pool.template.system, []).append(pool)
    actions: list[Action] = [
        Action(f"scouts:free:{s.actor_id}", f"stop the single-probe scout job {s.actor_id} and free {s.ship}: the "
               "`scout` rule puts it into the system's one scout operation",
               StopOperation(operation_id=s.actor_id, release=True)) for s in bare_scouts(obs)]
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
