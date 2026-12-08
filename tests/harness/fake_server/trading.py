"""The fake's purchase, sell and refuel endpoints."""
import math

import httpx

from harness.fake_server.fakes import FakeGood, FakeShip
from harness.fake_server.markets import _Markets
from harness.fake_server.responses import _error, _ok


class _Trading(_Markets):
    """Buying and selling cargo, and refuelling."""

    def _purchase(self, ship: FakeShip, body: dict) -> httpx.Response:
        symbol, units = body.get("symbol"), body.get("units", 0)
        if ship.status != "DOCKED":
            return _error(400, 4244, "ship is not docked")
        wp = self.waypoints[ship.location]
        good = wp.goods.get(symbol)
        if symbol == "FUEL" and wp.sells_fuel:  # FUEL as cargo, at the market's fuel price
            good = FakeGood("EXCHANGE", self.fuel_price, self.fuel_volume)
        if good is None or good.type == "IMPORT":
            return _error(400, 4601, f"{symbol} is not sold here")
        if not 1 <= units <= good.volume:
            return _error(400, 4604, f"at most {good.volume} units per transaction")
        if ship.cargo_units + units > ship.cargo_capacity:
            return _error(400, 4217, "cargo exceeds the ship's capacity")
        price = good.price * units
        if price > self.credits:
            return _error(400, 4600, "insufficient funds")
        self.credits -= price
        ship.cargo[symbol] = ship.cargo.get(symbol, 0) + units
        transaction = {"waypointSymbol": ship.location, "shipSymbol": ship.symbol, "tradeSymbol": symbol,
                       "type": "PURCHASE", "units": units, "pricePerUnit": good.price, "totalPrice": price,
                       "timestamp": self.clock.now().isoformat()}
        good.price += good.price_step
        return _ok({"agent": self._agent_json(), "cargo": self._cargo_json(ship), "transaction": transaction},
                   status=201)

    def _sell(self, ship: FakeShip, body: dict) -> httpx.Response:
        """Any good the market lists can be sold there; each sale lowers its sell price by `sell_step`."""
        symbol, units = body.get("symbol"), body.get("units", 0)
        if ship.status != "DOCKED":
            return _error(400, 4244, "ship is not docked")
        good = self.waypoints[ship.location].goods.get(symbol)
        if good is None:
            return _error(400, 4602, f"{symbol} is not traded here")
        if not 1 <= units <= good.volume:
            return _error(400, 4604, f"at most {good.volume} units per transaction")
        if ship.cargo.get(symbol, 0) < units:
            return _error(400, 4219, f"the ship does not hold {units} {symbol}")
        price = good.sell_price * units
        self.credits += price
        ship.cargo[symbol] -= units
        if not ship.cargo[symbol]:
            del ship.cargo[symbol]
        transaction = {"waypointSymbol": ship.location, "shipSymbol": ship.symbol, "tradeSymbol": symbol,
                       "type": "SELL", "units": units, "pricePerUnit": good.sell_price, "totalPrice": price,
                       "timestamp": self.clock.now().isoformat()}
        good.sell = max(1, good.sell_price - good.sell_step)
        return _ok({"agent": self._agent_json(), "cargo": self._cargo_json(ship), "transaction": transaction},
                   status=201)

    def _refuel(self, ship: FakeShip, body: dict) -> httpx.Response:
        if ship.status != "DOCKED":
            return _error(400, 4244, "ship is not docked")
        if body.get("fromCargo"):
            return self._refuel_from_cargo(ship, body.get("units"))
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

    def _refuel_from_cargo(self, ship: FakeShip, units: int | None) -> httpx.Response:
        """
        Docked, anywhere (the real API's rules here are unchecked: see docs/architecture.md). `units` is ship fuel;
        each started 100 takes one FUEL unit from the hold, and the tank stops at its capacity.
        """
        room = ship.fuel_capacity - ship.fuel
        units = room if units is None else units
        if room <= 0:
            return _error(400, 4211, "ship is already full")
        market_units = math.ceil(units / 100)
        if ship.cargo.get("FUEL", 0) < market_units:
            return _error(400, 4219, f"the ship does not hold {market_units} FUEL")
        ship.cargo["FUEL"] -= market_units
        if not ship.cargo["FUEL"]:
            del ship.cargo["FUEL"]
        ship.fuel = min(ship.fuel_capacity, ship.fuel + units)
        transaction = {"waypointSymbol": ship.location, "shipSymbol": ship.symbol, "tradeSymbol": "FUEL",
                       "type": "PURCHASE", "units": market_units, "pricePerUnit": 0, "totalPrice": 0,
                       "timestamp": self.clock.now().isoformat()}
        return _ok({"agent": self._agent_json(), "fuel": self._fuel_json(ship), "cargo": self._cargo_json(ship),
                    "transaction": transaction})
