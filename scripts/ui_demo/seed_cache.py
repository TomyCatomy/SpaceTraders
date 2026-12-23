"""What scouts would have cached before HQ started: waypoints, markets with prices, shipyards and the gates."""
from datetime import datetime

from actors.fetch import FetchJumpGateState, FetchMarketState, FetchShipyardState, FetchWaypointsState
from models.systems.jump_gate import JumpGate
from models.systems.market import Market
from models.systems.shipyard import Shipyard
from models.systems.waypoint import Waypoint
from runtime.cache import SqlFetchCache
from scripts.ui_demo.world import HOME, OTHER, DemoServer


def seed_cache(cache: SqlFetchCache, server: DemoServer, now: datetime) -> None:
    server._drift(now)
    for system in (HOME, OTHER):
        _waypoints(cache, server, system, now)
    for symbol, wp in list(server.waypoints.items()):
        system = symbol.rsplit("-", 1)[0]
        probe = server.add_ship("PROBE-X", symbol, fuel=0, fuel_capacity=0)  # to be shown the prices
        if wp.marketplace:
            market = Market.model_validate(server._market({}, symbol).json()["data"])
            cache.store(FetchMarketState(system=system, waypoint=symbol, result=market, fetched_at=now))
        if wp.shipyard:
            yard = Shipyard.model_validate(server._shipyard({}, symbol).json()["data"])
            cache.store(FetchShipyardState(system=system, waypoint=symbol, result=yard, fetched_at=now))
        if wp.type == "JUMP_GATE":
            gate = JumpGate.model_validate(server._jump_gate({}, symbol).json()["data"])
            cache.store(FetchJumpGateState(system=system, waypoint=symbol, result=gate, fetched_at=now))
        del server.ships[probe.symbol]


def _waypoints(cache: SqlFetchCache, server: DemoServer, system: str, now: datetime) -> None:
    found = [Waypoint.model_validate(server._waypoint_json(wp)) for s, wp in server.waypoints.items()
             if s.startswith(f"{system}-")]
    cache.store(FetchWaypointsState(system=system, result=found, total=len(found), complete=True, fetched_at=now))
