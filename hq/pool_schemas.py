"""Request bodies and response models of the allocation routes (pools, holds, manual job assignment)."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from runtime.control import ShipsOrCount


class Location(BaseModel):
    system: str
    waypoint: str
    nav_status: str
    arrival: datetime | None
    cargo: str  # "units/capacity"
    fuel: str  # "current/capacity"


class CopyView(BaseModel):
    """A pool ship's running copy of the template."""
    kind: str
    phase: str
    status: str
    paused: bool
    summary: str  # the active path of called sub-actors, e.g. "cyclical:TASK > travel:HOP > navigate:ARRIVE"
    in_task: bool | None  # cyclical copies: in the middle of its task (removing it then interrupts the task)
    busy_until: datetime | None
    failures: int
    last_error: str | None


class PoolMember(BaseModel):
    ship: str
    copy_actor_id: str | None  # None once its copy has ended (the ship is idle in the pool)
    copy_state: CopyView | None = Field(alias="copy")
    outcome: str | None  # how its copy ended: DONE, FAILED: ..., CANCELLED: ...
    location: Location | None  # as of the dispatcher's last scan


class Candidate(BaseModel):
    """A ship outside the pool: it may join now if `free` and `problems` is empty."""
    ship: str
    role: str
    frame: str
    free: bool  # no actor holds it
    held_by: list[str]
    held: bool  # held from the dispatcher (manual)
    reserved: bool  # policy.reserved
    job: str | None  # the dispatcher job running on it
    problems: list[str]  # why it does not meet the pool's prerequisites
    location: Location | None


class Releasing(BaseModel):
    copy_actor_id: str
    allow_finish_task: bool


class PoolView(BaseModel):
    actor_id: str
    kind: str  # multi_ship or multi_ship_cyclical
    status: str
    phase: str
    paused: bool
    cyclical: bool
    template_kind: str
    template: dict[str, Any]
    prerequisites: dict[str, Any]
    completed: int  # copies that ended DONE
    last_error: str | None
    ships: list[PoolMember]
    releasing: list[Releasing]  # copies of removed ships that have not ended yet
    lent: list[str] = []  # ships lent out by the dispatcher; the pool waits for them before it may end
    reruns: dict[str, str] = {}  # ship -> when its copy, which ended out of work, runs again (ISO time)
    candidates: list[Candidate]


class AddShipsBody(BaseModel):
    ships: list[str] = Field(min_length=1)
    inits: dict[str, dict[str, Any]] = {}


class RemoveShipsBody(ShipsOrCount):
    hold: bool = True


class MoveShipsBody(ShipsOrCount):
    to_actor_id: str
    inits: dict[str, dict[str, Any]] = {}


class ShipsBody(BaseModel):
    ships: list[str] = Field(min_length=1)


class AssignJobBody(BaseModel):
    job: str
    params: dict[str, Any] = {}
    replace: bool = False  # cancel the single-ship actor holding the ship first (its id in `cancelled`)
