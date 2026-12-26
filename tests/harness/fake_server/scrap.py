"""The fake's scrap endpoints: a docked ship at a shipyard is sold for `scrap_value` and removed."""
import httpx

from harness.fake_server.fakes import FakeShip
from harness.fake_server.register import _Register
from harness.fake_server.responses import _ok, _refusal


class _Scrapping(_Register):
    scrap_value: int = 10_000
    scrapped: tuple[str, ...] = ()

    def _scrap_quote(self, ship: FakeShip, body: dict) -> httpx.Response:
        return self._scrap_refusal(ship) or _ok({"transaction": self._scrap_json(ship)})

    def _scrap(self, ship: FakeShip, body: dict) -> httpx.Response:
        if refused := self._scrap_refusal(ship):
            return refused
        transaction = self._scrap_json(ship)
        del self.ships[ship.symbol]
        self.scrapped = (*self.scrapped, ship.symbol)
        self.credits += self.scrap_value
        return _ok({"agent": self._agent_json(), "transaction": transaction})

    def _scrap_refusal(self, ship: FakeShip) -> httpx.Response | None:
        return _refusal((ship.status == "IN_TRANSIT", 400, 4214, "ship is in transit"),
                        (ship.status != "DOCKED", 400, 4244, "ship is not docked"),
                        (not self.waypoints[ship.location].shipyard, 400, 4263, "no shipyard here"))

    def _scrap_json(self, ship: FakeShip) -> dict:
        return {"waypointSymbol": ship.location, "shipSymbol": ship.symbol, "totalPrice": self.scrap_value,
                "timestamp": self.clock.now().isoformat()}
