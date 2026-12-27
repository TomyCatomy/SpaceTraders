"""The fake's market, shipyard and waypoint endpoints."""
import httpx

from harness.fake_server.fakes import FakeGood, FakeShip, FakeShipType, FakeWaypoint
from harness.fake_server.json_views import _Json, _system_of
from harness.fake_server.responses import _error, _ok, _page, _parts_json, _refusal


class _Markets(_Json):
    """Reading waypoints, markets and shipyards; buying ships."""

    def _list_waypoints(self, params, system: str) -> httpx.Response:
        """Paginated like the real API: `page` from 1, `limit` 1-20 (default 10), optional `traits` filter."""
        wanted = params.get("traits")
        matching = [wp for wp in self.waypoints.values()
                    if (wanted is None or wanted in self._traits(wp)) and _system_of(wp.symbol) == system]
        return _page(params, [self._waypoint_json(wp) for wp in matching])

    def _get_waypoint(self, params, symbol: str) -> httpx.Response:
        wp = self.waypoints.get(symbol)
        return _error(404, 4001, "no such waypoint") if wp is None else _ok(self._waypoint_json(wp))

    def _supply_chain(self, params) -> httpx.Response:
        return _ok({"exportToImportMap": self.supply_chain})

    def _market(self, params, symbol: str) -> httpx.Response:
        wp = self.waypoints.get(symbol)
        if wp is None or not wp.marketplace:
            return _error(404, 4001, "no market at this waypoint")
        lists = {"EXPORT": "exports", "IMPORT": "imports", "EXCHANGE": "exchange"}
        market = {"symbol": symbol, "exports": [], "imports": [], "exchange": []}
        market[wp.fuel_listed_as].append({"symbol": "FUEL", "name": "Fuel", "description": "fuel"})
        for good, info in wp.goods.items():
            market[lists[info.type]].append({"symbol": good, "name": good.title(), "description": good})
        if self._present(symbol):
            market |= {"tradeGoods": self._trade_goods(wp), "transactions": []}
        return _ok(market)

    def _trade_goods(self, wp: FakeWaypoint) -> list[dict]:
        """Prices, shown only while a ship of the agent is there; FUEL first."""
        fuel = FakeGood({"exports": "EXPORT", "imports": "IMPORT", "exchange": "EXCHANGE"}[wp.fuel_listed_as],
                        self.fuel_price, self.fuel_volume)
        return [{"symbol": good, "type": info.type, "tradeVolume": info.volume, "supply": "MODERATE",
                 "activity": "WEAK", "purchasePrice": info.price, "sellPrice": info.sell_price}
                for good, info in [("FUEL", fuel), *wp.goods.items()]]

    def _present(self, waypoint: str) -> bool:
        return any(s.location == waypoint and s.status != "IN_TRANSIT" for s in self.ships.values())

    def _shipyard(self, params, symbol: str) -> httpx.Response:
        wp = self.waypoints.get(symbol)
        if wp is None or not wp.shipyard:
            return _error(404, 4001, "no shipyard at this waypoint")
        shipyard = {"symbol": symbol, "shipTypes": [{"type": t} for t in wp.shipyard], "modificationsFee": 100}
        if self._present(symbol):
            shipyard |= {"ships": [_offer_json(t, spec) for t, spec in wp.shipyard.items()], "transactions": []}
        return _ok(shipyard)

    def _purchase_ship(self, body: dict) -> httpx.Response:
        ship_type, symbol = body.get("shipType"), body.get("waypointSymbol")
        wp = self.waypoints.get(symbol)
        sold = wp is not None and ship_type in wp.shipyard
        refused = _refusal((not sold, 400, 4605, f"{ship_type} is not sold at {symbol}"),
                           (not self._present(symbol), 400, 4245, "a ship of the agent must be at the shipyard")) or \
            _refusal((wp.shipyard[ship_type].price > self.credits, 400, 4216, "insufficient funds"))
        if refused is not None:
            return refused
        spec = wp.shipyard[ship_type]
        self.credits -= spec.price
        ship = self._new_ship(symbol, spec)
        transaction = {"waypointSymbol": symbol, "shipSymbol": ship_type, "shipType": ship_type, "price": spec.price,
                       "agentSymbol": self.agent_symbol, "timestamp": self.clock.now().isoformat()}
        spec.price += spec.price_step
        return _ok({"agent": self._agent_json(), "ship": self._ship_json(ship), "transaction": transaction},
                   status=201)

    def _new_ship(self, waypoint: str, spec: FakeShipType) -> FakeShip:
        """A docked ship of `spec` at `waypoint`, under the first free <agent>-n symbol (TESTER-n by default)."""
        n = len(self.ships) + 1
        while f"{self.agent_symbol}-{n}" in self.ships:
            n += 1
        return self.add_ship(f"{self.agent_symbol}-{n}", waypoint, status="DOCKED", fuel=spec.fuel_capacity,
                             fuel_capacity=spec.fuel_capacity, speed=spec.speed, role=spec.role, frame=spec.frame,
                             cargo_capacity=spec.cargo_capacity, reactor=spec.reactor, engine=spec.engine,
                             mounts=list(spec.mounts), modules=list(spec.modules))


def _offer_json(ship_type: str, spec: FakeShipType) -> dict:
    return {"type": ship_type, "name": ship_type.title(), "description": ship_type, "supply": "MODERATE",
            "activity": "WEAK", "purchasePrice": spec.price, "crew": {"required": 0, "capacity": 0},
            **_parts_json(spec.frame, spec.reactor, spec.engine, spec.speed, spec.fuel_capacity, spec.mounts,
                          spec.modules)}
