"""ShipPrerequisites: what a ship must have to join a pool."""
from pydantic import BaseModel

from actors.jobs import ShipInfo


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
