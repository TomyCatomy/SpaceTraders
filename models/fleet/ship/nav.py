"""A ship's navigation: where it is, its route and flight mode."""
from datetime import datetime

from pydantic import BaseModel


class ShipNavRouteWaypoint(BaseModel):
    symbol: str
    type: str
    systemSymbol: str
    x: int
    y: int


class ShipRoute(BaseModel):
    destination: ShipNavRouteWaypoint
    origin: ShipNavRouteWaypoint
    departureTime: datetime
    arrival: datetime


# Name used by the API spec.
ShipNavRoute = ShipRoute


class ShipNav(BaseModel):
    systemSymbol: str
    waypointSymbol: str
    route: ShipRoute
    status: str
    flightMode: str
