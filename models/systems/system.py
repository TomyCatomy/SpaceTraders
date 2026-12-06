from typing import List, Optional

from pydantic import BaseModel

from models.systems.waypoint import WaypointOrbital


class SystemFaction(BaseModel):
    symbol: str


class SystemWaypoint(BaseModel):
    """Abbreviated waypoint embedded in a System (the API's SystemWaypoint schema)."""
    symbol: str
    type: str
    x: int
    y: int
    orbitals: List[WaypointOrbital]
    orbits: Optional[str] = None


class System(BaseModel):
    symbol: str
    sectorSymbol: str
    type: str
    x: int
    y: int
    waypoints: List[SystemWaypoint]
    factions: List[SystemFaction]
    constellation: Optional[str] = None
    name: Optional[str] = None
