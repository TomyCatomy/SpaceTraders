"""The pool states, and the prerequisites a ship must meet to join a pool."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, SerializeAsAny, field_validator

from actors.cyclical import CyclicalState, Prepare
from actors.jobs import ShipInfo
from runtime.leases import ship_lease
from runtime.parts import load_state, with_ship
from runtime.state import BaseState


class ShipPrerequisites(BaseModel):
    """What a ship must have to join a pool. Every given condition must hold; an empty one always does."""
    roles: list[str] = []  # registration role is one of these, e.g. ["HAULER", "COMMAND"]
    frames: list[str] = []  # frame symbol is one of these
    mounts: list[str] = []  # for each entry, some mount whose symbol starts with it, e.g. "MOUNT_MINING_LASER"
    system: str | None = None
    min_cargo_capacity: int = 0
    min_fuel_capacity: int = 0
    can_survey: bool | None = None  # True: needs a surveyor mount; False: must have none

    def problems(self, ship: ShipInfo) -> list[str]:
        """Why `ship` does not qualify; empty when it does."""
        checks = [(bool(self.roles) and ship.role not in self.roles, f"role {ship.role} not in {self.roles}"),
                  (bool(self.frames) and ship.frame not in self.frames, f"frame {ship.frame} not in {self.frames}")]
        checks += [(not any(m.startswith(mount) for m in ship.mounts), f"no {mount} mount") for mount in self.mounts]
        return [message for failed, message in checks + self._capacity_checks(ship) if failed]

    def _capacity_checks(self, ship: ShipInfo) -> list[tuple[bool, str]]:
        return [(self.system is not None and ship.system != self.system, f"in {ship.system}, not {self.system}"),
                (ship.cargo_capacity < self.min_cargo_capacity,
                 f"cargo capacity {ship.cargo_capacity} < {self.min_cargo_capacity}"),
                (ship.fuel_capacity < self.min_fuel_capacity,
                 f"fuel capacity {ship.fuel_capacity} < {self.min_fuel_capacity}"),
                (self.can_survey is not None and ship.can_survey != self.can_survey,
                 "no surveyor mount" if self.can_survey else "has a surveyor mount")]


NO_WORK_RERUN = timedelta(minutes=15)  # a copy that ended out of work (`out_of_work()`) runs again after this


class PoolPhase(StrEnum):
    RUN = "RUN"  # take finished copies, start copies for ships that have none yet (or a rerun is due), wait
    END = "END"  # copies all ended, no rerun waits, no ship on loan: DONE, or FAILED if a copy did not end DONE


class MultiShipState(BaseState):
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
