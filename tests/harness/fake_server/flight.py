"""The fake's flight and cargo-moving endpoints."""
from datetime import timedelta

import httpx

from actors.routing import fuel_cost, travel_seconds
from harness.fake_server.fakes import FakeShip
from harness.fake_server.json_views import _system_of
from harness.fake_server.responses import _error, _ok, _refusal, _unload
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
        refused = _refusal((dest not in self.waypoints, 404, 4001, "waypoint not found"),
                           (ship.status == "IN_TRANSIT", 400, 4214, "ship is in transit"),
                           (ship.status != "IN_ORBIT", 400, 4236, "ship is not in orbit"),
                           (dest == ship.location, 400, 4204, "ship is already at the destination"),
                           (_system_of(dest or "") != _system_of(ship.location), 400, 4202,
                            "the destination is in another system"))
        distance = 0 if refused is not None else self._distance(ship.location, dest)
        cost = fuel_cost(distance, ship.flight_mode, ship.fuel_capacity)
        refused = refused or _refusal((cost > ship.fuel, 400, 4203, "insufficient fuel"))
        if refused is not None:
            return refused
        ship.fuel -= cost
        self.flights.append((ship.symbol, dest, ship.flight_mode, cost))
        ship.origin, ship.destination, ship.departure = ship.location, dest, self.clock.now()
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
        refused = _refusal((target is None, 404, 4231, "receiving ship not found"),
                           (target is ship, 400, 4233, "cannot transfer to the same ship")) or \
            _refusal(*_transfer_checks(ship, target, symbol, units))
        if refused is not None:
            return refused
        _unload(ship.cargo, symbol, units)
        target.cargo[symbol] = target.cargo.get(symbol, 0) + units
        return _ok({"cargo": self._cargo_json(ship), "targetCargo": self._cargo_json(target)})

    def _jettison(self, ship: FakeShip, body: dict) -> httpx.Response:
        symbol, units = body.get("symbol"), body.get("units", 0)
        refused = _refusal(*_holds(ship, symbol, units))
        if refused is not None:
            return refused
        _unload(ship.cargo, symbol, units)
        return _ok({"cargo": self._cargo_json(ship)})


def _holds(ship: FakeShip, symbol: str, units: int) -> list[tuple]:
    """`_refusal` checks: the ship holds `units` (at least one) of `symbol`."""
    return [(symbol not in ship.cargo, 400, 4218, f"the ship holds no {symbol}"),
            (units < 1 or ship.cargo.get(symbol, 0) < units, 400, 4219, f"the ship does not hold {units} {symbol}")]


def _transfer_checks(ship: FakeShip, target: FakeShip, symbol: str, units: int) -> list[tuple]:
    """`_refusal` checks of a transfer between two different ships."""
    apart = "IN_TRANSIT" in (ship.status, target.status) or ship.location != target.location
    return [(apart, 400, 4234, "the ships are not at the same waypoint"),
            (ship.status != target.status, 400, 4271, "both ships must be docked or both in orbit"),
            *_holds(ship, symbol, units),
            (target.cargo_units + units > target.cargo_capacity, 400, 4217, "the receiving ship has no room")]
