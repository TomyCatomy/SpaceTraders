"""The `station` job: travel to a waypoint and stay there."""
from typing import Any

from actors.jobs.context import ShipInfo
from actors.jobs.registry import JOBS
from actors.travel import TravelState
from runtime.state import BaseState


def station(ship: ShipInfo, params: dict[str, Any]) -> BaseState | None:
    """Keep a ship at `params["waypoint"]`: travel there unless it is there or on its way. A waypoint in another
    system needs `params["jump"]` (TravelTo `allow_jump`: through our gate, one jump)."""
    waypoint = params["waypoint"]
    if ship.waypoint == waypoint:
        return None
    return TravelState(ship=ship.symbol, dest=waypoint, dock=params.get("dock", True),
                       allow_jump=bool(params.get("jump", False)))


JOBS.register("station", station, "travel to params.waypoint (dock: params.dock, default true; jump: true to go "
                                  "through the gate to another system) and stay there")
