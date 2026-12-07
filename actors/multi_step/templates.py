"""Editing a step's CyclicalState templates: hold, re-reads, release and caps."""
from typing import Callable

from actors.cyclical import CyclicalState
from actors.multi_step.stand_state import StandByState, StandPhase
from actors.sequence import SequenceState
from actors.supply import AcquireState
from runtime.parts import apply_to_parts, wake
from runtime.state import BaseState


def _set_hold(ship: str, cargo: dict[str, int]) -> Callable[[BaseState], None]:
    """The hold of `ship` as a transfer response showed it, for its waiting stand-by node."""
    def change(node: BaseState) -> None:
        if isinstance(node, StandByState) and node.ship == ship and node.sub is None and not node.finished:
            node.cargo = dict(cargo)
            node.held = cargo.get(node.good, 0)
            wake(node)
    return apply_to_parts(StandByState, change)


def _reread(node: BaseState) -> None:
    """Read the ship again (a transfer was refused, or may have been applied unseen)."""
    if isinstance(node, StandByState) and node.sub is None and not node.finished and node.phase is StandPhase.WAIT:
        node.phase = StandPhase.SHIP
        node.ready = False
        wake(node)


def _release(node: BaseState) -> None:
    if isinstance(node, StandByState) and not node.finished and not node.released:
        node.released = True
        if node.sub is None:
            wake(node)


def _cap(units: int) -> Callable[[BaseState], None]:
    """Lower a leg's acquisition cap to `units` (running or not started yet)."""
    def change(node: BaseState) -> None:
        if isinstance(node, AcquireState) and not node.finished and units < node.units:
            node.units = units
    return change


def task_parts(task: BaseState | None) -> list[BaseState]:
    """A template task as a list of parts: none, the steps of a sequence, or the one actor."""
    if task is None:
        return []
    if isinstance(task, SequenceState):
        return list(task.steps)
    return [task]


def _acquisition(template: CyclicalState) -> AcquireState | None:
    return next((p for p in task_parts(template.task) if isinstance(p, AcquireState)), None)
