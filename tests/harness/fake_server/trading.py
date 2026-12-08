"""The fake's purchase, sell and refuel endpoints."""
import math

import httpx

from harness.fake_server.fakes import FakeGood, FakeShip
from harness.fake_server.markets import _Markets
from harness.fake_server.responses import _error, _ok, _refusal, _transaction, _unload


class _Trading(_Markets):
    """Buying and selling cargo, and refuelling."""

    def _purchase(self, ship: FakeShip, body: dict) -> httpx.Response:
        symbol, units = body.get("symbol"), body.get("units", 0)
        good = self._for_sale(ship.location, symbol)
        refused = _refusal((ship.status != "DOCKED", 400, 4244, "ship is not docked"),
                           (good is None or good.type == "IMPORT", 400, 4601, f"{symbol} is not sold here")) or \
            _refusal((not 1 <= units <= good.volume, 400, 4604, f"at most {good.volume} units per transaction"),
                     (ship.cargo_units + units > ship.cargo_capacity, 400, 4217, "cargo exceeds the ship's capacity"),
                     (good.price * units > self.credits, 400, 4600, "insufficient funds"))
        if refused is not None:
            return refused
        self.credits -= good.price * units
        ship.cargo[symbol] = ship.cargo.get(symbol, 0) + units
        transaction = _transaction(ship, symbol, "PURCHASE", units, good.price, good.price * units, self.clock.now())
        good.price += good.price_step
        return self._traded(ship, transaction)

    def _for_sale(self, waypoint: str, symbol: str) -> FakeGood | None:
        """The market's good; FUEL as cargo wherever fuel is sold, at the market's fuel price."""
        if symbol == "FUEL" and self.waypoints[waypoint].sells_fuel:
            return FakeGood("EXCHANGE", self.fuel_price, self.fuel_volume)
        return self.waypoints[waypoint].goods.get(symbol)

    def _traded(self, ship: FakeShip, transaction: dict) -> httpx.Response:
        return _ok({"agent": self._agent_json(), "cargo": self._cargo_json(ship), "transaction": transaction},
                   status=201)

    def _sell(self, ship: FakeShip, body: dict) -> httpx.Response:
        """Any good the market lists can be sold there; each sale lowers its sell price by `sell_step`."""
        symbol, units = body.get("symbol"), body.get("units", 0)
        good = self.waypoints[ship.location].goods.get(symbol)
        refused = _refusal((ship.status != "DOCKED", 400, 4244, "ship is not docked"),
                           (good is None, 400, 4602, f"{symbol} is not traded here")) or \
            _refusal((not 1 <= units <= good.volume, 400, 4604, f"at most {good.volume} units per transaction"),
                     (ship.cargo.get(symbol, 0) < units, 400, 4219, f"the ship does not hold {units} {symbol}"))
        if refused is not None:
            return refused
        self.credits += good.sell_price * units
        _unload(ship.cargo, symbol, units)
        transaction = _transaction(ship, symbol, "SELL", units, good.sell_price, good.sell_price * units,
                                   self.clock.now())
        good.sell = max(1, good.sell_price - good.sell_step)
        return self._traded(ship, transaction)

    def _refuel(self, ship: FakeShip, body: dict) -> httpx.Response:
        if ship.status != "DOCKED":
            return _error(400, 4244, "ship is not docked")
        if body.get("fromCargo"):
            return self._refuel_from_cargo(ship, body.get("units"))
        market_units = math.ceil((ship.fuel_capacity - ship.fuel) / 100)
        refused = _refusal((not self.waypoints[ship.location].sells_fuel, 400, 4601, "no fuel sold here"),
                           (ship.fuel >= ship.fuel_capacity, 400, 4211, "ship is already full"),
                           (market_units * self.fuel_price > self.credits, 400, 4600, "insufficient funds"))
        if refused is not None:
            return refused
        self.credits -= market_units * self.fuel_price
        ship.fuel = ship.fuel_capacity
        transaction = _transaction(ship, "FUEL", "PURCHASE", market_units, self.fuel_price,
                                   market_units * self.fuel_price, self.clock.now())
        return _ok({"agent": self._agent_json(), "fuel": self._fuel_json(ship), "transaction": transaction})

    def _refuel_from_cargo(self, ship: FakeShip, units: int | None) -> httpx.Response:
        """
        Docked, anywhere (the real API's rules here are unchecked: see docs/architecture.md). `units` is ship fuel;
        each started 100 takes one FUEL unit from the hold, and the tank stops at its capacity.
        """
        units = ship.fuel_capacity - ship.fuel if units is None else units
        market_units = math.ceil(units / 100)
        refused = _refusal((ship.fuel >= ship.fuel_capacity, 400, 4211, "ship is already full"),
                           (ship.cargo.get("FUEL", 0) < market_units, 400, 4219,
                            f"the ship does not hold {market_units} FUEL"))
        if refused is not None:
            return refused
        _unload(ship.cargo, "FUEL", market_units)
        ship.fuel = min(ship.fuel_capacity, ship.fuel + units)
        transaction = _transaction(ship, "FUEL", "PURCHASE", market_units, 0, 0, self.clock.now())
        return _ok({"agent": self._agent_json(), "fuel": self._fuel_json(ship), "cargo": self._cargo_json(ship),
                    "transaction": transaction})
