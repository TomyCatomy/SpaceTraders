"""The FakeServer with what the UI needs to look real: orbitals, supply levels, wandering prices, a no-go rock."""
from datetime import datetime

import httpx

from harness.fake_server import FakeServer
from harness.fake_server.fakes import FakeWaypoint
from harness.fake_server.responses import _error
from scripts.ui_demo.world import noise
from scripts.ui_demo.world.geography import HOME, RESTRICTED
from scripts.ui_demo.world.goods import SUPPLY

AGENT = "HALCYON"


class DemoServer(FakeServer):
    """Prices wander around their base (never drifting away), so routes keep paying for hours."""

    base_prices: dict[tuple[str, str], tuple[int, int]]

    def _agent_json(self) -> dict:
        return {**super()._agent_json(), "headquarters": f"{HOME}-A1"}

    def _waypoint_json(self, wp: FakeWaypoint) -> dict:
        system = wp.symbol.rsplit("-", 1)[0]
        family = [w for w in self.waypoints.values()
                  if w is not wp and (w.x, w.y) == (wp.x, wp.y) and w.symbol.rsplit("-", 1)[0] == system]
        parent = wp.type in ("PLANET", "GAS_GIANT")
        parents = [w.symbol for w in family if w.type in ("PLANET", "GAS_GIANT")]
        return {**super()._waypoint_json(wp), "orbitals": [{"symbol": w.symbol} for w in family] if parent else [],
                **({} if parent or not parents else {"orbits": parents[0]}), "faction": {"symbol": "COSMIC"}}

    def _trade_goods(self, wp: FakeWaypoint) -> list[dict]:
        goods = super()._trade_goods(wp)
        for good in goods:
            good["supply"], good["activity"] = SUPPLY[good["type"]]
        return goods

    def _drift(self, now: datetime) -> None:
        for (waypoint, symbol), (price, sell) in self.base_prices.items():
            good = self.waypoints[waypoint].goods[symbol]
            factor = noise.factor(waypoint, symbol, now)
            good.price, good.sell = max(1, round(price * factor)), max(1, round(sell * factor))

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/navigate") and RESTRICTED.encode() in request.content:
            return _error(400, 4001, f"waypoint {RESTRICTED} is restricted: the reactor shielding is not rated for it")
        return super().handle(request)
