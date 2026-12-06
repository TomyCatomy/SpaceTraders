"""
In-memory SpaceTraders for tests. Implements only the endpoints actors use so far; extend it with each new actor.

Rules mirror the real API where it matters to actors (orbit/dock/navigate preconditions, fuel use, arrival time,
refuel cost). Fuel use and flight time use the same formulas as the planner (actors/routing.py). Ships in transit
arrive lazily when a request observes them after arrival.
"""
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

from actors.routing import fuel_cost, travel_seconds
from runtime.clock import FakeClock


@dataclass
class FakeWaypoint:
    symbol: str
    x: int
    y: int
    type: str = "PLANET"
    sells_fuel: bool = True
    marketplace: bool = True
    fuel_listed_as: str = "exchange"  # where a marketplace lists FUEL: exchange / exports (sold) or imports (not sold)


@dataclass
class FakeShip:
    symbol: str
    location: str
    status: str = "DOCKED"
    fuel: int = 400
    fuel_capacity: int = 400
    speed: int = 30
    role: str = "COMMAND"
    frame: str = "FRAME_FRIGATE"
    origin: str = ""
    destination: str = ""
    departure: datetime | None = None
    arrival: datetime | None = None


@dataclass
class FakeServer:
    clock: FakeClock = field(default_factory=FakeClock)
    credits: int = 100_000
    fuel_price: int = 72  # per 100 fuel units, i.e. one market unit
    system: str = "X1-TEST"
    waypoints: dict[str, FakeWaypoint] = field(default_factory=dict)
    ships: dict[str, FakeShip] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)
    on_request: Callable[[str], None] | None = None  # called with "METHOD /path" before a request is handled

    def add_waypoint(self, symbol: str, x: int, y: int, sells_fuel: bool = True, marketplace: bool | None = None,
                     fuel_listed_as: str = "exchange") -> FakeWaypoint:
        """A waypoint that sells fuel is a marketplace; one that does not may still be (listing FUEL as an import)."""
        marketplace = sells_fuel if marketplace is None else marketplace
        if sells_fuel and fuel_listed_as == "imports":
            raise ValueError("a market that only imports FUEL does not sell it")
        self.waypoints[symbol] = FakeWaypoint(symbol, x, y, sells_fuel=sells_fuel, marketplace=marketplace,
                                              fuel_listed_as=fuel_listed_as if sells_fuel else "imports")
        return self.waypoints[symbol]

    def add_ship(self, symbol: str, location: str, **kwargs) -> FakeShip:
        self.ships[symbol] = FakeShip(symbol, location, origin=location, destination=location, **kwargs)
        return self.ships[symbol]

    def snapshot(self) -> dict:
        """Observable game state, for comparing runs (times excluded)."""
        self._advance()
        return {"credits": self.credits,
                "ships": {s.symbol: (s.status, s.location, s.fuel) for s in self.ships.values()}}

    # --- HTTP -------------------------------------------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        self._advance()
        path = request.url.path.removeprefix("/v2")
        self.calls.append(f"{request.method} {path}")
        if self.on_request is not None:
            self.on_request(self.calls[-1])
        body = json.loads(request.content) if request.content else {}
        if request.method == "GET" and path == "/my/agent":
            return _ok(self._agent_json())
        if request.method == "GET" and path == "/my/ships":
            return _page(request.url.params, [self._ship_json(s) for s in self.ships.values()])
        for method, pattern, handler in self._routes():
            match = re.fullmatch(pattern, path)
            if match and method == request.method:
                ship = self.ships.get(match.group(1))
                if ship is None:
                    return _error(404, 3000, "ship not found")
                return handler(ship, body)
        for method, pattern, handler in self._system_routes():
            match = re.fullmatch(pattern, path)
            if match and method == request.method:
                if match.group(1) != self.system:
                    return _error(404, 0, "system not found")
                return handler(request.url.params, *match.groups()[1:])
        return _error(404, 0, f"fake server has no route for {request.method} {path}")

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def _routes(self):
        ship = r"/my/ships/([^/]+)"
        return [
            ("GET", ship, lambda s, b: _ok(self._ship_json(s))),
            ("POST", ship + "/orbit", self._orbit),
            ("POST", ship + "/dock", self._dock),
            ("POST", ship + "/navigate", self._navigate),
            ("POST", ship + "/refuel", self._refuel),
        ]

    def _system_routes(self):
        waypoints = r"/systems/([^/]+)/waypoints"
        return [
            ("GET", waypoints, self._list_waypoints),
            ("GET", waypoints + r"/([^/]+)/market", self._market),
        ]

    def _list_waypoints(self, params, *_) -> httpx.Response:
        """Paginated (`_page`), with an optional `traits` filter."""
        wanted = params.get("traits")
        matching = [wp for wp in self.waypoints.values() if wanted is None or wanted in self._traits(wp)]
        return _page(params, [self._waypoint_json(wp) for wp in matching])

    def _market(self, params, symbol: str) -> httpx.Response:
        wp = self.waypoints.get(symbol)
        if wp is None or not wp.marketplace:
            return _error(404, 4001, "no market at this waypoint")
        listings = {"exports": [], "imports": [], "exchange": []}
        listings[wp.fuel_listed_as].append({"symbol": "FUEL", "name": "Fuel", "description": "fuel"})
        market = {"symbol": symbol, **listings}
        if any(s.location == symbol and s.status != "IN_TRANSIT" for s in self.ships.values()):
            # Like the real API: prices only while one of our ships is there.
            listing = {"exports": "EXPORT", "imports": "IMPORT", "exchange": "EXCHANGE"}[wp.fuel_listed_as]
            market["tradeGoods"] = [{"symbol": "FUEL", "type": listing, "tradeVolume": 100, "supply": "MODERATE",
                                     "purchasePrice": self.fuel_price, "sellPrice": self.fuel_price - 2}]
        return _ok(market)

    def _orbit(self, ship: FakeShip, body: dict) -> httpx.Response:
        if ship.status == "IN_TRANSIT":
            return _error(400, 4214, "ship is in transit")
        ship.status = "IN_ORBIT"
        return _ok({"nav": self._nav_json(ship)})

    def _dock(self, ship: FakeShip, body: dict) -> httpx.Response:
        if ship.status == "IN_TRANSIT":
            return _error(400, 4214, "ship is in transit")
        ship.status = "DOCKED"
        return _ok({"nav": self._nav_json(ship)})

    def _navigate(self, ship: FakeShip, body: dict) -> httpx.Response:
        dest = body.get("waypointSymbol")
        if dest not in self.waypoints:
            return _error(404, 4001, "waypoint not found")
        if ship.status == "IN_TRANSIT":
            return _error(400, 4214, "ship is in transit")
        if ship.status != "IN_ORBIT":
            return _error(400, 4236, "ship is not in orbit")
        if dest == ship.location:
            return _error(400, 4204, "ship is already at the destination")
        distance = self._distance(ship.location, dest)
        cost = fuel_cost(distance, fuel_capacity=ship.fuel_capacity)
        if cost > ship.fuel:
            return _error(400, 4203, "insufficient fuel")
        ship.fuel -= cost
        ship.origin, ship.destination = ship.location, dest
        ship.departure = self.clock.now()
        ship.arrival = ship.departure + timedelta(seconds=travel_seconds(distance, ship.speed))
        ship.status = "IN_TRANSIT"
        return _ok({"nav": self._nav_json(ship), "fuel": self._fuel_json(ship), "events": []})

    def _refuel(self, ship: FakeShip, body: dict) -> httpx.Response:
        if ship.status != "DOCKED":
            return _error(400, 4244, "ship is not docked")
        if not self.waypoints[ship.location].sells_fuel:
            return _error(400, 4601, "no fuel sold here")
        units = ship.fuel_capacity - ship.fuel
        if units <= 0:
            return _error(400, 4211, "ship is already full")
        market_units = math.ceil(units / 100)
        price = market_units * self.fuel_price
        if price > self.credits:
            return _error(400, 4600, "insufficient funds")
        self.credits -= price
        ship.fuel = ship.fuel_capacity
        transaction = {"waypointSymbol": ship.location, "shipSymbol": ship.symbol, "tradeSymbol": "FUEL",
                       "type": "PURCHASE", "units": market_units, "pricePerUnit": self.fuel_price,
                       "totalPrice": price, "timestamp": self.clock.now().isoformat()}
        return _ok({"agent": self._agent_json(), "fuel": self._fuel_json(ship), "transaction": transaction})

    # --- state ------------------------------------------------------------------------------------------------

    def _advance(self) -> None:
        now = self.clock.now()
        for ship in self.ships.values():
            if ship.status == "IN_TRANSIT" and ship.arrival is not None and ship.arrival <= now:
                ship.status, ship.location = "IN_ORBIT", ship.destination

    def _distance(self, a: str, b: str) -> float:
        wa, wb = self.waypoints[a], self.waypoints[b]
        return math.hypot(wa.x - wb.x, wa.y - wb.y)

    # --- JSON -------------------------------------------------------------------------------------------------

    @staticmethod
    def _traits(wp: FakeWaypoint) -> list[str]:
        return ["MARKETPLACE"] if wp.marketplace else []

    def _waypoint_json(self, wp: FakeWaypoint) -> dict:
        return {**self._route_waypoint(wp.symbol), "orbitals": [],
                "traits": [{"symbol": t, "name": t.title(), "description": t} for t in self._traits(wp)]}

    def _route_waypoint(self, symbol: str) -> dict:
        wp = self.waypoints[symbol]
        return {"symbol": symbol, "type": wp.type, "systemSymbol": self.system, "x": wp.x, "y": wp.y}

    def _nav_json(self, ship: FakeShip) -> dict:
        now = self.clock.now().isoformat()
        return {
            "systemSymbol": self.system,
            "waypointSymbol": ship.location,
            "route": {"origin": self._route_waypoint(ship.origin),
                      "destination": self._route_waypoint(ship.destination),
                      "departureTime": (ship.departure.isoformat() if ship.departure else now),
                      "arrival": (ship.arrival.isoformat() if ship.arrival else now)},
            "status": ship.status,
            "flightMode": "CRUISE",
        }

    def _fuel_json(self, ship: FakeShip) -> dict:
        return {"current": ship.fuel, "capacity": ship.fuel_capacity}

    def _agent_json(self) -> dict:
        return {"accountId": "acct", "symbol": "TESTER", "headquarters": "X1-TEST-A1", "credits": self.credits,
                "startingFaction": "COSMIC", "shipCount": len(self.ships)}

    def _ship_json(self, ship: FakeShip) -> dict:
        part = {"name": "p", "description": "d", "condition": 1.0, "integrity": 1.0, "requirements": {}}
        return {
            "symbol": ship.symbol,
            "registration": {"name": ship.symbol, "factionSymbol": "COSMIC", "role": ship.role},
            "nav": self._nav_json(ship),
            "crew": {"current": 1, "required": 1, "capacity": 1, "rotation": "STRICT", "morale": 100, "wages": 0},
            "frame": {**part, "symbol": ship.frame, "moduleSlots": 1, "mountingPoints": 1,
                      "fuelCapacity": ship.fuel_capacity},
            "reactor": {**part, "symbol": "REACTOR_FISSION_I", "powerOutput": 1},
            "engine": {**part, "symbol": "ENGINE_ION_DRIVE_I", "speed": ship.speed},
            "cooldown": {"shipSymbol": ship.symbol, "totalSeconds": 0, "remainingSeconds": 0},
            "modules": [],
            "mounts": [],
            "cargo": {"capacity": 40, "units": 0, "inventory": []},
            "fuel": self._fuel_json(ship),
        }


def _ok(data: dict) -> httpx.Response:
    return httpx.Response(200, json={"data": data})


def _page(params, items: list[dict]) -> httpx.Response:
    """Paginated like the real API: `page` from 1, `limit` 1-20 (default 10)."""
    page, limit = int(params.get("page", 1)), int(params.get("limit", 10))
    if not 1 <= limit <= 20 or page < 1:
        return _error(400, 4000, "invalid page or limit")
    return httpx.Response(200, json={"data": items[(page - 1) * limit:page * limit],
                                     "meta": {"total": len(items), "page": page, "limit": limit}})


def _error(status: int, code: int, message: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": message}})
