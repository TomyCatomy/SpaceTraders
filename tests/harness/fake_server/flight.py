"""The fake's flight and cargo-moving endpoints."""
from datetime import timedelta

import httpx

from actors.routing import fuel_cost, travel_seconds
from harness.fake_server.fakes import FakeShip
from harness.fake_server.responses import _error, _ok
from harness.fake_server.trading import _Trading


class _Flight(_Trading):
    """Orbit, dock, navigate and flight mode; moving cargo between ships and jettisoning it."""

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
        cost = fuel_cost(distance, ship.flight_mode, ship.fuel_capacity)
        if cost > ship.fuel:
            return _error(400, 4203, "insufficient fuel")
        ship.fuel -= cost
        ship.origin, ship.destination = ship.location, dest
        ship.departure = self.clock.now()
        ship.arrival = ship.departure + timedelta(seconds=travel_seconds(distance, ship.speed, ship.flight_mode))
        ship.status = "IN_TRANSIT"
        return _ok({"nav": self._nav_json(ship), "fuel": self._fuel_json(ship), "events": []})

    def _set_flight_mode(self, ship: FakeShip, body: dict) -> httpx.Response:
        mode = body.get("flightMode")
        if mode not in ("CRUISE", "DRIFT", "BURN", "STEALTH"):
            return _error(422, 4000, f"invalid flight mode {mode}")
        if ship.status == "IN_TRANSIT":
            return _error(400, 4214, "ship is in transit")
        ship.flight_mode = mode
        return _ok({"nav": self._nav_json(ship), "fuel": self._fuel_json(ship), "events": []})

    def _transfer(self, ship: FakeShip, body: dict) -> httpx.Response:
        target = self.ships.get(body.get("shipSymbol"))
        symbol, units = body.get("tradeSymbol"), body.get("units", 0)
        if target is None:
            return _error(404, 4231, "receiving ship not found")
        if target is ship:
            return _error(400, 4233, "cannot transfer to the same ship")
        if "IN_TRANSIT" in (ship.status, target.status) or ship.location != target.location:
            return _error(400, 4234, "the ships are not at the same waypoint")
        if ship.status != target.status:
            return _error(400, 4271, "both ships must be docked or both in orbit")
        if symbol not in ship.cargo:
            return _error(400, 4218, f"the ship holds no {symbol}")
        if units < 1 or ship.cargo[symbol] < units:
            return _error(400, 4219, f"the ship does not hold {units} {symbol}")
        if target.cargo_units + units > target.cargo_capacity:
            return _error(400, 4217, "the receiving ship has no room")
        ship.cargo[symbol] -= units
        if not ship.cargo[symbol]:
            del ship.cargo[symbol]
        target.cargo[symbol] = target.cargo.get(symbol, 0) + units
        return _ok({"cargo": self._cargo_json(ship), "targetCargo": self._cargo_json(target)})

    def _jettison(self, ship: FakeShip, body: dict) -> httpx.Response:
        symbol, units = body.get("symbol"), body.get("units", 0)
        if symbol not in ship.cargo:
            return _error(400, 4218, f"the ship holds no {symbol}")
        if units < 1 or ship.cargo[symbol] < units:
            return _error(400, 4219, f"the ship does not hold {units} {symbol}")
        ship.cargo[symbol] -= units
        if not ship.cargo[symbol]:
            del ship.cargo[symbol]
        return _ok({"cargo": self._cargo_json(ship)})
