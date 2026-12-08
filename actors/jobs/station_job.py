"""The `station` job: travel to a waypoint and stay there."""
from typing import Any

from actors.jobs.context import ShipInfo
from actors.jobs.registry import JOBS
from actors.travel import TravelState
from runtime.state import BaseState


def station(ship: ShipInfo, params: dict[str, Any]) -> BaseState | None:
    """Keep a ship at `params["waypoint"]` (in its own system): travel there unless it is there or on its way."""
    waypoint = params["waypoint"]
    if ship.waypoint == waypoint:
        return None
    return TravelState(ship=ship.symbol, dest=waypoint, dock=params.get("dock", True))


JOBS.register("station", station, "travel to params.waypoint (dock: params.dock, default true) and stay there")
