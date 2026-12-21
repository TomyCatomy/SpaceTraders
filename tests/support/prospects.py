"""Shared helpers of the opportunity tests: the two-system gate world with a route at home too, and cached yards."""
from datetime import datetime

from actors.fetch import FetchShipyardState
from harness.fake_server import FakeServer
from models.fleet.ship import Ship
from models.systems.shipyard import Shipyard
from runtime.cache import SqlFetchCache, system_of
from support.jump import A1, B1, T0, two_systems


def trade_world(antimatter: int = 5_000) -> FakeServer:
    """`support.jump.two_systems` plus FOOD exported at A1 for 20 and bought at B1 for 100: a route at home. The
    inter routes (COPPER B1 -> X1-NB-M1, IRON X1-NB-M2 -> A1) earn more per trip after their jump, less per hour."""
    server = two_systems(antimatter=antimatter)
    server.add_good(A1, "FOOD", "EXPORT", price=20, volume=10)
    server.add_good(B1, "FOOD", "IMPORT", price=110, volume=10, sell=100)
    return server


def store_yard(cache: SqlFetchCache, waypoint: str, prices: dict[str, int], at: datetime = T0) -> None:
    """A priced read of a shipyard at `waypoint` selling `prices` (ship type -> price), as a ship of ours there sees
    it (the waypoint's coordinates come from the system's cached waypoints, if any)."""
    server = FakeServer()
    server.add_waypoint(waypoint, 0, 0)
    for ship_type, price in prices.items():
        server.add_shipyard(waypoint, ship_type, price=price)
    server.add_ship("YARD-PROBE", waypoint)
    shipyard = Shipyard.model_validate(server._shipyard({}, waypoint).json()["data"])
    cache.store(FetchShipyardState(system=system_of(waypoint), waypoint=waypoint, result=shipyard, fetched_at=at))


def cache_ship(cache: SqlFetchCache, server: FakeServer, symbol: str, at: datetime = T0) -> None:
    """The ship `symbol` of `server` as a full read left it in the cache (position, speed and tank)."""
    cache.note_ship(Ship.model_validate(server._ship_json(server.ships[symbol])), at)
