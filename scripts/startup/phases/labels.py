"""LABELS: the operations the run owns carry `startup` and the phase they were first seen in (an operator's filter)."""
from dataclasses import replace

from scripts.startup.actions import Action
from scripts.startup.api import UpdateOperation
from scripts.startup.observe import Observation
from scripts.startup.progress import Phase


def label_operations(obs: Observation, phase: Phase) -> list[Action]:
    """The trade pool, the extraction and the gate without the `startup` label (made by an older controller, or by
    `StartActor`: the gate) get it, with `startup:<phase>`. Quiet: routine bookkeeping."""
    owned = [s for s in (obs.trade_pool(), *obs.of_kind("extraction"), *obs.of_kind("build_gate")) if s is not None]
    actions = []
    for state in owned:
        view = obs.operations.get(state.actor_id)
        if view is not None and "startup" not in view["labels"]:
            labels = [*view["labels"], "startup", f"startup:{phase}"]
            action = Action(f"label:{state.actor_id}", f"label {view['kind']} {state.actor_id} {labels}",
                            UpdateOperation(operation_id=state.actor_id, labels=labels))
            actions.append(replace(action, quiet=True))
    return actions
