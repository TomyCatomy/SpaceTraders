"""
In-memory SpaceTraders for tests. Implements only the endpoints actors use so far; extend it with each new actor.

Rules mirror the real API where it matters to actors (orbit/dock/navigate preconditions, fuel use, arrival time,
refuel cost), with simplified numbers. Ships in transit arrive lazily when a request observes them after arrival.
"""
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

from runtime.clock import FakeClock


@dataclass
class FakeWaypoint:
    symbol: str
    x: int
    y: int
    type: str = "PLANET"
    sells_fuel: bool = True


@dataclass
class FakeShip:
    symbol: str
    location: str
    status: str = "DOCKED"
    fuel: int = 400
    fuel_capacity: int = 400
    speed: int = 30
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

    def add_waypoint(self, symbol: str, x: int, y: int, sells_fuel: bool = True) -> FakeWaypoint:
        self.waypoints[symbol] = FakeWaypoint(symbol, x, y, sells_fuel=sells_fuel)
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
        body = json.loads(request.content) if request.content else {}
        for method, pattern, handler in self._routes():
            match = re.fullmatch(pattern, path)
            if match and method == request.method:
                ship = self.ships.get(match.group(1))
                if ship is None:
                    return _error(404, 3000, "ship not found")
                return handler(ship, body)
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
        cost = max(1, round(distance))
        if cost > ship.fuel:
            return _error(400, 4203, "insufficient fuel")
        ship.fuel -= cost
        ship.origin, ship.destination = ship.location, dest
        ship.departure = self.clock.now()
        ship.arrival = ship.departure + timedelta(seconds=round(15 + distance * 25 / ship.speed))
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
            "registration": {"name": ship.symbol, "factionSymbol": "COSMIC", "role": "COMMAND"},
            "nav": self._nav_json(ship),
            "crew": {"current": 1, "required": 1, "capacity": 1, "rotation": "STRICT", "morale": 100, "wages": 0},
            "frame": {**part, "symbol": "FRAME_FRIGATE", "moduleSlots": 1, "mountingPoints": 1,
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


def _error(status: int, code: int, message: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": message}})
