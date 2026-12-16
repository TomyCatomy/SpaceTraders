"""Response models and requests of the fleet routes (`/fleet/ships*`, design: docs/design/operations.md, 2.5)."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel


class RequestView(BaseModel):
    """A ready-made request: what to send to do `label` (a fix, an action)."""
    label: str
    method: str
    path: str
    body: dict[str, Any] | None = None


class ShipLocation(BaseModel):
    system: str
    waypoint: str  # where it is, or where it is going while in transit


class ShipNav(BaseModel):
    status: str
    arrival: datetime | None


class Gauge(BaseModel):
    capacity: int


class FuelView(Gauge):
    current: int


class CargoView(Gauge):
    units: int


class IncomingView(BaseModel):
    buyer: str  # the actor that bought it and has not let go yet
    to: str  # job | pool | extraction | held: where the handover goes
    job: str | None
    reason: str | None  # why it will be held instead of going where it was meant to


class FleetShip(BaseModel):
    """One ship. `state`: idle (nobody has it, rules may use it), working (an operation holds it), incoming (bought or
    being handed over, promised to someone) or held (kept from automation until an operator acts)."""
    symbol: str
    state: str
    operation_id: str | None  # the operation (top-level actor) holding it; for a lent ship the borrower
    operation_kind: str | None
    role: str | None  # its role there (`borrowed` for a lent ship the borrower has not leased yet)
    site: str | None
    home_operation_id: str | None  # a lent ship: the operation it was lent from
    lent: bool
    incoming: IncomingView | None
    held_reason: str | None
    eligible_at: datetime | None  # idle and backing off after a failed job: no new job before then
    job_failures: int
    last_outcome: str | None = None  # idle / held ship: how its last dispatcher job ended
    previous_outcome: str | None = None  # a ship working now: how an EARLIER job ended (not the current state)
    registration_role: str
    frame: str
    mounts: list[str] = []  # mount symbols (MOUNT_MINING_LASER_I, MOUNT_GAS_SIPHON_I, ...)
    location: ShipLocation
    nav: ShipNav
    fuel: FuelView
    cargo: CargoView
    actions: list[RequestView]
