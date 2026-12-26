"""What a job factory may look at: the idle ships (ShipInfo) and the JobContext."""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Mapping

from pydantic import BaseModel, computed_field

from models.fleet.ship import Ship
from runtime.state import BaseState


class ShipInfo(BaseModel):
    """What the dispatcher knows about a ship from its last scan (`GET /my/ships`)."""
    symbol: str
    role: str  # registration role, e.g. COMMAND, EXCAVATOR, HAULER, SATELLITE
    frame: str  # frame symbol, e.g. FRAME_FRIGATE, FRAME_PROBE
    system: str
    waypoint: str  # where it is, or where it is going while IN_TRANSIT
    nav_status: str  # DOCKED, IN_ORBIT, IN_TRANSIT
    arrival: datetime | None = None
    fuel: int = 0
    fuel_capacity: int = 0
    cargo_units: int = 0
    cargo_capacity: int = 0
    mounts: list[str] = []  # mount symbols, e.g. MOUNT_SURVEYOR_I, MOUNT_MINING_LASER_II (empty in older scans)

    @computed_field
    @property
    def can_survey(self) -> bool:
        """Has a surveyor mount (MOUNT_SURVEYOR_I/II/III)."""
        return any(m.startswith("MOUNT_SURVEYOR") for m in self.mounts)

    def landed(self, now: datetime) -> "ShipInfo":
        """A ship whose flight has ended is in orbit: a cached ship says IN_TRANSIT until its next action."""
        if self.nav_status != "IN_TRANSIT" or self.arrival is None or self.arrival > now:
            return self
        return self.model_copy(update={"nav_status": "IN_ORBIT"})

    @classmethod
    def from_ship(cls, ship: Ship) -> "ShipInfo":
        return cls(symbol=ship.symbol, role=ship.registration.role, frame=ship.frame.symbol,
                   system=ship.nav.systemSymbol, waypoint=ship.nav.waypointSymbol, nav_status=ship.nav.status,
                   arrival=ship.nav.route.arrival, fuel=ship.fuel.current, fuel_capacity=ship.fuel.capacity,
                   cargo_units=ship.cargo.units, cargo_capacity=ship.cargo.capacity,
                   mounts=[m.symbol for m in ship.mounts])


@dataclass(frozen=True)
class JobContext:
    """What a `wants_context` factory may look at besides the ship. Read only; factories still make no API calls."""
    now: datetime
    cache: Any = None  # the StepContext's FetchCache (e.g. SqlFetchCache), or None
    leases: Mapping[str, list[str]] = field(default_factory=dict)  # resource -> holders (LeaseTable.snapshot())
    refused: Mapping[str, list[str]] = field(default_factory=dict)  # job -> targets it failed on for good (skipped)
    # The ships the dispatcher considers idle right now (this one included), for jobs that share work among ships.
    idle_ships: Mapping[str, ShipInfo] = field(default_factory=dict)
    # Returns the live states of the running top-level actors (e.g. to see what other jobs already cover).
    running_states: Callable[[], list[BaseState]] | None = None

    def running(self) -> list[BaseState]:
        """Live states of the running top-level actors; [] when the context was built without them."""
        return [] if self.running_states is None else list(self.running_states())

    @property
    def reader(self) -> Any:
        """The cache's `CacheReader` (runtime/cache.py), or None when there is no cache or it has no reader."""
        return getattr(self.cache, "reader", None)
