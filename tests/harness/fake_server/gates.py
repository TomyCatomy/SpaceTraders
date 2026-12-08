"""The fake's jump gates and gate construction, and waypoints of other systems (by symbol: X1-SYS-WP is in X1-SYS)."""
import re

import httpx

from harness.fake_server.contracts import _Contracts
from harness.fake_server.fakes import FakeWaypoint
from harness.fake_server.json_views import _system_of
from harness.fake_server.responses import _error, _ok, _refusal, _unload


class _Gates(_Contracts):
    """Jump gates (`add_gate`): their connections and construction; waypoints in several systems."""

    def add_gate(self, symbol: str, x: int, y: int, connections: list[str],
                 materials: dict[str, tuple[int, int]] | None = None) -> FakeWaypoint:
        """A JUMP_GATE waypoint (a marketplace selling FUEL) linked to `connections` (gate symbols); `materials`
        (good -> (required, fulfilled)) makes it under construction until each is fulfilled."""
        wp = self.add_waypoint(symbol, x, y)
        wp.type, wp.connections, wp.materials = "JUMP_GATE", list(connections), dict(materials or {})
        return wp

    def _systems(self) -> set[str]:
        return {self.system} | {_system_of(symbol) for symbol in self.waypoints}

    def _jump_gate(self, params, symbol: str) -> httpx.Response:
        wp = self.waypoints.get(symbol)
        if wp is None or wp.type != "JUMP_GATE":
            return _error(400, 4001, "not a jump gate")
        return _ok({"symbol": symbol, "connections": wp.connections})

    def _construction(self, params, symbol: str) -> httpx.Response:
        wp = self.waypoints.get(symbol)
        if wp is None or wp.type != "JUMP_GATE":
            return _error(404, 4001, "no construction site here")
        return _ok(self._construction_json(wp))

    def _construction_json(self, wp: FakeWaypoint) -> dict:
        materials = [{"tradeSymbol": good, "required": req, "fulfilled": done}
                     for good, (req, done) in wp.materials.items()]
        return {"symbol": wp.symbol, "materials": materials, "isComplete": not _under_construction(wp)}

    def _supply_route(self, request: httpx.Request, path: str, body: dict) -> httpx.Response | None:
        """`POST /systems/{s}/waypoints/{w}/construction/supply`: the ship (docked at the site) hands over cargo."""
        match = re.fullmatch(r"/systems/([^/]+)/waypoints/([^/]+)/construction/supply", path)
        if request.method != "POST" or match is None:
            return None
        wp, ship = self.waypoints.get(match.group(2)), self.ships.get(body.get("shipSymbol"))
        good, units = body.get("tradeSymbol"), body.get("units", 0)
        refused = _refusal((ship is None, 404, 3000, "ship not found"),
                           (wp is None or not _under_construction(wp), 400, 4802, "not under construction")) or \
            _refusal(*_supply_checks(wp, ship, good, units))
        if refused is not None:
            return refused
        _unload(ship.cargo, good, units)
        required, done = wp.materials[good]
        wp.materials[good] = (required, done + units)
        return _ok({"construction": self._construction_json(wp), "cargo": self._cargo_json(ship)}, status=201)


def _under_construction(wp: FakeWaypoint) -> bool:
    return any(done < req for req, done in wp.materials.values())


def _supply_checks(wp: FakeWaypoint, ship, good: str, units: int) -> list[tuple]:
    """`_refusal` checks of supplying `units` of `good` to the site `wp` from `ship`."""
    required, done = wp.materials.get(good, (0, 0))
    return [(ship.location != wp.symbol, 400, 4802, f"the ship is not at {wp.symbol}"),
            (ship.status != "DOCKED", 400, 4244, "ship is not docked"),
            (good not in wp.materials, 400, 4800, f"{good} is not required here"),
            (units < 1 or done + units > required, 400, 4801, f"supplying {units} {good} exceeds what is required"),
            (ship.cargo.get(good, 0) < units, 400, 4219, f"the ship does not hold {units} {good}")]
