"""The pool states, and the prerequisites a ship must meet to join a pool."""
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
        out = []
        if self.roles and ship.role not in self.roles:
            out.append(f"role {ship.role} not in {self.roles}")
        if self.frames and ship.frame not in self.frames:
            out.append(f"frame {ship.frame} not in {self.frames}")
        for mount in self.mounts:
            if not any(m.startswith(mount) for m in ship.mounts):
                out.append(f"no {mount} mount")
        if self.system is not None and ship.system != self.system:
            out.append(f"in {ship.system}, not {self.system}")
        if ship.cargo_capacity < self.min_cargo_capacity:
            out.append(f"cargo capacity {ship.cargo_capacity} < {self.min_cargo_capacity}")
        if ship.fuel_capacity < self.min_fuel_capacity:
            out.append(f"fuel capacity {ship.fuel_capacity} < {self.min_fuel_capacity}")
        if self.can_survey is not None and ship.can_survey != self.can_survey:
            out.append("no surveyor mount" if self.can_survey else "has a surveyor mount")
        return out


class PoolPhase(StrEnum):
    RUN = "RUN"  # take finished copies, start copies for ships that have none yet, wait
    END = "END"  # every copy has ended (their outcomes are saved): DONE, or FAILED if one did not end DONE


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

    @field_validator("template", mode="before")
    @classmethod
    def _load_template(cls, value: Any) -> Any:
        return load_state(value)

    def claims(self) -> set[str]:
        return {ship_lease(ship) for ship in self.ships}

    def pending_parts(self) -> list[BaseState]:
        return [self.template]

    def idle(self) -> list[str]:
        """Ships whose copy has ended, in pool order."""
        return [ship for ship in self.ships if ship in self.outcomes]

    def build_copy(self, ship: str) -> BaseState:
        """The copy of the template that `ship` runs: a fresh state with the ship filled in."""
        return with_ship(self.template, ship)

    def forget(self, ship: str) -> None:
        """Drop what the pool keeps about a ship that leaves it (its running copy is handled by the caller)."""
        self.outcomes.pop(ship, None)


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
