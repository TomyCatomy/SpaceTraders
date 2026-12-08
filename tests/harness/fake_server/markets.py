"""The fake's market, shipyard and waypoint endpoints."""
import httpx

from harness.fake_server.fakes import FakeGood
from harness.fake_server.json_views import _Json
from harness.fake_server.responses import _error, _ok, _page, _parts_json


class _Markets(_Json):
    """Reading waypoints, markets and shipyards; buying ships."""

    def _list_waypoints(self, params, *_) -> httpx.Response:
        """Paginated like the real API: `page` from 1, `limit` 1-20 (default 10), optional `traits` filter."""
        wanted = params.get("traits")
        matching = [wp for wp in self.waypoints.values() if wanted is None or wanted in self._traits(wp)]
        return _page(params, [self._waypoint_json(wp) for wp in matching])

    def _market(self, params, symbol: str) -> httpx.Response:
        wp = self.waypoints.get(symbol)
        if wp is None or not wp.marketplace:
            return _error(404, 4001, "no market at this waypoint")
        listings = {"exports": [], "imports": [], "exchange": []}
        listings[wp.fuel_listed_as].append({"symbol": "FUEL", "name": "Fuel", "description": "fuel"})
        lists = {"EXPORT": "exports", "IMPORT": "imports", "EXCHANGE": "exchange"}
        for good, info in wp.goods.items():
            listings[lists[info.type]].append({"symbol": good, "name": good.title(), "description": good})
        market = {"symbol": symbol, **listings}
        if any(s.location == symbol and s.status != "IN_TRANSIT" for s in self.ships.values()):
            fuel = FakeGood({"exports": "EXPORT", "imports": "IMPORT", "exchange": "EXCHANGE"}[wp.fuel_listed_as],
                            self.fuel_price, self.fuel_volume)
            market["tradeGoods"] = [
                {"symbol": good, "type": info.type, "tradeVolume": info.volume, "supply": "MODERATE",
                 "activity": "WEAK", "purchasePrice": info.price, "sellPrice": info.sell_price}
                for good, info in [("FUEL", fuel), *wp.goods.items()]]
            market["transactions"] = []
        return _ok(market)

    def _present(self, waypoint: str) -> bool:
        return any(s.location == waypoint and s.status != "IN_TRANSIT" for s in self.ships.values())

    def _shipyard(self, params, symbol: str) -> httpx.Response:
        wp = self.waypoints.get(symbol)
        if wp is None or not wp.shipyard:
            return _error(404, 4001, "no shipyard at this waypoint")
        shipyard = {"symbol": symbol, "shipTypes": [{"type": t} for t in wp.shipyard], "modificationsFee": 100}
        if self._present(symbol):
            shipyard["ships"] = [
                {"type": t, "name": t.title(), "description": t, "supply": "MODERATE", "activity": "WEAK",
                 "purchasePrice": spec.price, "crew": {"required": 0, "capacity": 0},
                 **_parts_json(spec.frame, spec.reactor, spec.engine, spec.speed, spec.fuel_capacity, spec.mounts,
                               spec.modules)}
                for t, spec in wp.shipyard.items()]
            shipyard["transactions"] = []
        return _ok(shipyard)

    def _purchase_ship(self, body: dict) -> httpx.Response:
        ship_type, symbol = body.get("shipType"), body.get("waypointSymbol")
        wp = self.waypoints.get(symbol)
        if wp is None or ship_type not in wp.shipyard:
            return _error(400, 4605, f"{ship_type} is not sold at {symbol}")
        if not self._present(symbol):
            return _error(400, 4245, "a ship of the agent must be at the shipyard")
        spec = wp.shipyard[ship_type]
        if spec.price > self.credits:
            return _error(400, 4216, "insufficient funds")
        self.credits -= spec.price
        n = len(self.ships) + 1
        while f"TESTER-{n}" in self.ships:
            n += 1
        ship = self.add_ship(f"TESTER-{n}", symbol, status="DOCKED", fuel=spec.fuel_capacity,
                             fuel_capacity=spec.fuel_capacity, speed=spec.speed, role=spec.role, frame=spec.frame,
                             cargo_capacity=spec.cargo_capacity, reactor=spec.reactor, engine=spec.engine,
                             mounts=list(spec.mounts), modules=list(spec.modules))
        transaction = {"waypointSymbol": symbol, "shipSymbol": ship_type, "shipType": ship_type, "price": spec.price,
                       "agentSymbol": "TESTER", "timestamp": self.clock.now().isoformat()}
        spec.price += spec.price_step
        return _ok({"agent": self._agent_json(), "ship": self._ship_json(ship), "transaction": transaction},
                   status=201)
