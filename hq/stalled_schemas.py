"""Response models of `GET /actors/stalled` and the stalled counts in `GET /health`."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel

DEFAULT_STALLED_MINUTES = 20.0  # no progress for this long counts as stalled (and as idle, for a ship)


class StalledActorView(BaseModel):
    """A running, unpaused actor that has run steps without progress (runtime/stalled.py)."""
    actor_id: str
    kind: str
    parent_id: str | None
    ships: list[str]
    phase: str  # its active path, "kind:PHASE > kind:PHASE"
    since: datetime  # its (or a running descendant's) last progress
    idle_steps: int  # steps run since without progress
    reason: str  # what it waits for (e.g. a contract's `waiting`), next step, last error
    stalled_children: list[str]  # stalled actors it spawned, listed here rather than on their own


class IdleShipView(BaseModel):
    """A ship no actor has held for a while (at most since HQ started)."""
    ship: str
    role: str
    since: datetime
    held: bool  # held from the dispatcher (`/fleet/ships/hold`)
    reason: str
    location: dict[str, Any] | None


class StalledView(BaseModel):
    minutes: float
    actors: list[StalledActorView]
    parked: list[StalledActorView] = []  # waiting by design (a stay, a handover, a probe between rounds): not stalled
    ships: list[IdleShipView]


class StalledCounts(BaseModel):
    minutes: float
    actors: int
    ships: int
    parked: int = 0

    @classmethod
    def of(cls, view: dict[str, Any]) -> "StalledCounts":
        return cls(minutes=view["minutes"], actors=len(view["actors"]), ships=len(view["ships"]),
                   parked=len(view.get("parked", [])))
