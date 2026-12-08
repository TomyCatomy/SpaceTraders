"""ProspectSystems' state."""
from enum import StrEnum
from typing import Literal

from models.systems.jump_gate import Construction
from runtime.state import BaseState


class ProspectPhase(StrEnum):
    WAYPOINTS = "WAYPOINTS"  # read the home system's waypoints (find its gate)
    SAW_WAYPOINTS = "SAW_WAYPOINTS"
    SAW_GATE = "SAW_GATE"
    SAW_CONSTRUCTION = "SAW_CONSTRUCTION"
    SAW_SYSTEM = "SAW_SYSTEM"  # a neighbour's waypoints were read
    SAW_MARKET = "SAW_MARKET"


class ProspectState(BaseState):
    kind: Literal["prospect"] = "prospect"
    phase: ProspectPhase = ProspectPhase.WAYPOINTS

    system: str  # the home system

    gate: str | None = None  # its jump gate
    gate_under_construction: bool | None = None
    construction: Construction | None = None  # what the gate still needs, if under construction
    connections: list[str] = []  # gates reachable from ours
    systems_todo: list[str] = []  # neighbours whose waypoints are still to read
    markets_todo: list[str] = []  # neighbours' markets still to read
    neighbour_gates: dict[str, bool | None] = {}  # neighbour system -> its gate under construction (None: unknown)
    markets_read: int = 0
    reason: str | None = None  # why it stopped early
