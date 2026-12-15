"""The pool states (a pool's members protocol is in members.py; ShipPrerequisites in prerequisites.py)."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, ClassVar, Literal

from pydantic import SerializeAsAny, field_validator

from actors.cyclical import CyclicalState, Prepare
from actors.multi_ship.members import PoolMembers
from actors.multi_ship.prerequisites import ShipPrerequisites
from runtime.leases import ship_lease
from runtime.parts import load_state, with_ship
from runtime.state import BaseState

NO_WORK_RERUN = timedelta(minutes=15)  # a copy that ended out of work (`out_of_work()`) runs again after this


class PoolPhase(StrEnum):
    RUN = "RUN"  # take finished copies, start copies for ships that have none yet (or a rerun is due), wait
    END = "END"  # copies all ended, no rerun waits, no ship on loan: DONE, or FAILED if a copy did not end DONE


class MultiShipState(PoolMembers, BaseState):
    kind: Literal["multi_ship"] = "multi_ship"
    phase: PoolPhase = PoolPhase.RUN

    template: SerializeAsAny[BaseState]  # run once per ship, with `ship` filled in
    prerequisites: ShipPrerequisites = ShipPrerequisites()

    ships: list[str] = []  # the pool, in the order added
    running: dict[str, str] = {}  # ship -> actor id of its running copy
    outcomes: dict[str, str] = {}  # ship -> how its copy ended ("DONE", "FAILED: ...", "CANCELLED: ..."); idle ships
    dropped: dict[str, bool] = {}  # running copies of removed ships -> allow_finish_task, until they have ended
    completed: int = 0  # copies that ended DONE
    reruns: dict[str, datetime] = {}  # ship -> when its copy, which ended out of work, runs again
    lent: list[str] = []  # ships the dispatcher lent out of the pool: it does not end until they are back or given up

    @field_validator("template", mode="before")
    @classmethod
    def _load_template(cls, value: Any) -> Any:
        return load_state(value)

    def claims(self) -> set[str]:
        return {ship_lease(ship) for ship in self.ships}

    def pending_parts(self) -> list[BaseState]:
        return [self.template]

    def idle(self) -> list[str]:
        """Ships whose copy has ended (for good, or until its rerun), in pool order."""
        return [ship for ship in self.ships if ship in self.outcomes or ship in self.reruns]

    def build_copy(self, ship: str) -> BaseState:
        """The copy of the template that `ship` runs: a fresh state with the ship filled in."""
        return with_ship(self.template, ship)

    def forget(self, ship: str) -> None:
        """Drop what the pool keeps about a ship that leaves it (its running copy is handled by the caller)."""
        self.outcomes.pop(ship, None)
        self.reruns.pop(ship, None)


class CyclicalMultiShipState(MultiShipState):
    """
    A pool whose template is a cyclical actor: each copy is one cycle on one ship. A ship may have its own init
    actor in `inits` (e.g. a trip from wherever it is to where the cycle starts): its copy runs that as its `init`
    part, with `prepare=INIT`, instead of the template's. Ships without one run the template as it is.
    """
    kind: Literal["multi_ship_cyclical"] = "multi_ship_cyclical"
    cyclical: ClassVar[bool] = True
    template: SerializeAsAny[CyclicalState]
    inits: dict[str, SerializeAsAny[BaseState]] = {}  # ship -> its own init actor (a template; `ship` is filled in)

    @field_validator("inits", mode="before")
    @classmethod
    def _load_inits(cls, value: Any) -> Any:
        return {ship: load_state(init) for ship, init in value.items()} if isinstance(value, dict) else value

    def build_copy(self, ship: str) -> BaseState:
        copy = with_ship(self.template, ship)
        init = self.inits.get(ship)
        if init is not None:
            copy.init = init.model_copy(deep=True)
            copy.prepare = Prepare.INIT
        return copy

    def forget(self, ship: str) -> None:
        super().forget(ship)
        self.inits.pop(ship, None)

    def pending_parts(self) -> list[BaseState]:
        return [self.template, *self.inits.values()]

    @field_validator("template", mode="before")
    @classmethod
    def _load_template(cls, value: Any) -> Any:
        value = load_state(value)
        if not isinstance(value, CyclicalState):
            kind = getattr(value, "kind", value)
            raise ValueError(f"a cyclical multi-ship actor needs a cyclical template, not {kind!r}")
        return value
