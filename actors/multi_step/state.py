"""MultiStepSupplier's state."""
from enum import StrEnum
from typing import Any, Literal

from pydantic import model_validator

from actors.cyclical import CyclicalState
from actors.multi_step.templates import _acquisition
from actors.supply import WAKE, SupplierState
from runtime.leases import ship_lease


class MultiPhase(StrEnum):
    SPAWN = "SPAWN"
    COLLECT = "COLLECT"
    TRANSFER = "TRANSFER"


class MultiStepSupplierState(SupplierState):
    kind: Literal["multi_step_supply"] = "multi_step_supply"
    phase: MultiPhase = MultiPhase.SPAWN

    steps: list[list[CyclicalState]]
    meet: list[str] = []  # where step i hands over to step i + 1

    # The batch: leg actor ids per step (restarts included), the first step's caps, finished legs' final states.
    legs: list[list[str]] = []
    leg_ships: dict[str, str] = {}  # leg actor id -> ship
    ship_legs: dict[str, str] = {}  # ship -> its latest leg's actor id
    caps: dict[str, int] = {}
    done_legs: dict[str, CyclicalState] = {}
    released: list[str] = []  # "receivers:<step>" / "offers:<step>": releases already sent
    cut_pending: bool = False
    transfer: dict[str, Any] | None = None  # the transfer chosen: giver, receiver, units, their leg ids
    problems: list[str] = []

    @model_validator(mode="after")
    def _check(self) -> "MultiStepSupplierState":
        self._check_legs()
        for i in range(len(self.meet), len(self.steps) - 1):
            if i > 0:
                raise ValueError(f"no meeting point between steps {i} and {i + 1}")
            self.meet.append(_acquisition(self.steps[0][0]).at)
        return self

    def _check_legs(self) -> None:
        if not self.steps or any(not step for step in self.steps):
            raise ValueError("a multi-step supplier needs at least one step, each with at least one leg")
        if any(_acquisition(leg) is None for leg in self.steps[0]):
            raise ValueError("every first-step leg's task needs an acquisition (an AcquireState)")
        if any(_acquisition(leg) is not None for step in self.steps[1:] for leg in step):
            raise ValueError("only first-step legs acquire")
        if len(set(self.ships())) != len(self.ships()):
            raise ValueError(f"a ship is in two legs: {self.ships()}")

    def claims(self) -> set[str]:
        return {ship_lease(ship) for ship in self.ships()}  # lent to the legs; the supplier transfers between them

    def ships(self) -> list[str]:
        return [leg.ship for step in self.steps for leg in step]

    def capacity(self, holds: dict[str, int]) -> int:
        return min(sum(holds.get(leg.ship, 0) for leg in step) for step in self.steps)

    def cut(self, units: int) -> None:
        self.units = units
        self.cut_pending = True
        if not self._step_done(0):
            self.pipeline = min(self.pipeline, max(0, units - self.dropped))
        if self.phase is not MultiPhase.SPAWN:
            self.busy_until = WAKE  # forward it to the legs now

    def _step_done(self, i: int) -> bool:
        return bool(self.legs) and all(leg in self.done_legs for leg in self.legs[i])
