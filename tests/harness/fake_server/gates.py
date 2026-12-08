"""The fake's jump gates and gate construction, and waypoints of other systems (by symbol: X1-SYS-WP is in X1-SYS)."""
import httpx

from harness.fake_server.contracts import _Contracts
from harness.fake_server.fakes import FakeWaypoint
from harness.fake_server.json_views import _system_of
from harness.fake_server.responses import _error, _ok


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
        materials = [{"tradeSymbol": good, "required": req, "fulfilled": done}
                     for good, (req, done) in wp.materials.items()]
        return _ok({"symbol": symbol, "materials": materials, "isComplete": not _under_construction(wp)})


def _under_construction(wp: FakeWaypoint) -> bool:
    return any(done < req for req, done in wp.materials.values())
