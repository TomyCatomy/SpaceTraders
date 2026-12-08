"""CyclicalState: one cycle's parts (init / reset / terminate / start condition / task) and its prepare flag."""
from enum import StrEnum
from typing import Any, Literal

from pydantic import SerializeAsAny, field_validator

from runtime.leases import ship_lease
from runtime.parts import load_state, load_states
from runtime.state import BaseState


class ConditionState(BaseState):
    """
    Base of start conditions: an actor that finishes DONE once its condition holds (`fulfilled=True`), or early,
    unfulfilled, when asked to stop (`stop_requested`).
    """
    ship: str | None = None
    fulfilled: bool = False
    stop_requested: bool = False


class Prepare(StrEnum):
    """What a cyclical actor runs before its condition and task."""
    INIT = "INIT"
    RESET = "RESET"
    TERMINATE = "TERMINATE"  # no more work: run `terminate` instead of the cycle, then end


class CyclePhase(StrEnum):
    PREPARE = "PREPARE"
    PREPARED = "PREPARED"
    STARTED = "STARTED"
    DONE_TASK = "DONE_TASK"
    TERMINATED = "TERMINATED"


class CyclicalState(BaseState):
    kind: Literal["cyclical"] = "cyclical"
    phase: CyclePhase = CyclePhase.PREPARE

    ship: str
    prepare: Prepare = Prepare.RESET
    init: SerializeAsAny[BaseState] | None = None  # get to where a cycle begins
    reset: SerializeAsAny[BaseState] | None = None  # back to square one before a later cycle
    terminate: SerializeAsAny[BaseState] | None = None  # wind down: no more cycles will come
    start: SerializeAsAny[ConditionState] | None = None  # None: the condition is always true
    task: SerializeAsAny[BaseState] | None = None
    stop_requested: bool = False  # skip what is left of the cycle

    results: list[SerializeAsAny[BaseState]] = []  # every finished part, in order
    ran_task: bool = False

    @field_validator("init", "reset", "terminate", "start", "task", mode="before")
    @classmethod
    def _load(cls, value: Any) -> Any:
        return load_state(value)

    @field_validator("results", mode="before")
    @classmethod
    def _load_results(cls, value: Any) -> Any:
        return load_states(value)

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}

    def pending_parts(self) -> list[BaseState]:
        parts = {
            CyclePhase.PREPARE: [self.init, self.reset, self.terminate, self.start, self.task],
            CyclePhase.PREPARED: [self.start, self.task],
            CyclePhase.STARTED: [self.task],
        }.get(self.phase, [])
        return [p for p in parts if p is not None]

    def done_parts(self) -> list[BaseState]:
        return list(self.results)

    def in_task(self) -> bool:
        """Whether its task (the main actor of the cycle) is running now."""
        return self.sub is not None and not self.sub.finished and self.resume == CyclePhase.DONE_TASK
