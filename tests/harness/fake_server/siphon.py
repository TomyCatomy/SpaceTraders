"""The fake's siphon endpoint (gas giants)."""
from datetime import timedelta

import httpx

from harness.fake_server.fakes import FakeShip
from harness.fake_server.mining import _Mining
from harness.fake_server.responses import _error, _ok, _refusal
from harness.fake_server.rules import SIPHON_COOLDOWN, SIPHON_YIELD, SIPHONABLE_TYPES


class _Siphon(_Mining):
    """Siphoning: like extracting, at a gas giant, with siphon mounts, without surveys."""

    def _siphon(self, ship: FakeShip, body: dict) -> httpx.Response:
        siphons = [m for m in ship.mounts if m in SIPHON_YIELD]
        refused = _refusal((not siphons, 400, 4258, "ship has no gas siphon"), *self._at_gas(ship))
        if refused is not None:
            return refused
        wp = self.waypoints[ship.location]
        wp.extracted += 1
        good = wp.deposits[(wp.extracted - 1) % len(wp.deposits)]
        if ship.cargo_units >= ship.cargo_capacity:
            return _error(400, 4228, "the cargo hold is full")
        units = min(ship.cargo_capacity - ship.cargo_units, sum(SIPHON_YIELD[m] for m in siphons))
        ship.cargo[good] = ship.cargo.get(good, 0) + units
        ship.cooldown_total = max(SIPHON_COOLDOWN[m] for m in siphons)
        ship.cooldown_until = self.clock.now() + timedelta(seconds=ship.cooldown_total)
        self.extractions.append((ship.symbol, good, units, None))
        return _ok({"siphon": {"shipSymbol": ship.symbol, "yield": {"symbol": good, "units": units}},
                    "cooldown": self._cooldown_json(ship), "cargo": self._cargo_json(ship), "events": []},
                   status=201)

    def _at_gas(self, ship: FakeShip) -> list[tuple]:
        wp = self.waypoints[ship.location]
        cooling = ship.cooldown_until is not None and ship.cooldown_until > self.clock.now()
        return [(ship.status == "IN_TRANSIT", 400, 4214, "ship is in transit"),
                (ship.status != "IN_ORBIT", 400, 4236, "ship must be in orbit to siphon"),
                (wp.type not in SIPHONABLE_TYPES or not wp.deposits, 400, 4259, "cannot siphon here"),
                (cooling, 409, 4000, "ship is on cooldown", {"cooldown": self._cooldown_json(ship)})]
