"""The fake's jumps between built, connected gates: one ANTIMATTER per jump and a reactor cooldown."""
from datetime import timedelta

import httpx

from harness.fake_server.fakes import FakeShip
from harness.fake_server.gates import _Gates, _under_construction
from harness.fake_server.responses import _ok, _refusal, _transaction


class _Jumps(_Gates):
    """`POST /my/ships/{ship}/jump`. The price is the origin gate's ANTIMATTER listing (`add_good`, its
    `price_step` applied after each jump), else `antimatter_price`; the cooldown is `jump_cooldown` seconds; each
    jump is logged in `jumps`."""

    def _jump(self, ship: FakeShip, body: dict) -> httpx.Response:
        dest = self.waypoints.get(body.get("waypointSymbol"))
        origin = self.waypoints.get(ship.location)
        refused = _refusal((ship.status == "IN_TRANSIT", 400, 4214, "ship is in transit"),
                           (ship.status != "IN_ORBIT", 400, 4236, "ship is not in orbit")) or \
            _refusal(*_gate_checks(origin, dest)) or \
            _refusal((self._cooling(ship), 409, 4000, "ship reactor is cooling down")) or \
            _refusal((self._antimatter(origin.symbol) > self.credits, 400, 4600, "insufficient credits"))
        if refused is not None:
            return refused
        return self._jumped(ship, origin.symbol, dest.symbol)

    def _cooling(self, ship: FakeShip) -> bool:
        return ship.cooldown_until is not None and ship.cooldown_until > self.clock.now()

    def _antimatter(self, gate: str) -> int:
        good = self.waypoints[gate].goods.get("ANTIMATTER")
        return self.antimatter_price if good is None else good.price

    def _jumped(self, ship: FakeShip, origin: str, dest: str) -> httpx.Response:
        now, price = self.clock.now(), self._antimatter(origin)
        self.credits -= price
        good = self.waypoints[origin].goods.get("ANTIMATTER")
        if good is not None:
            good.price += good.price_step
        transaction = _transaction(ship, "ANTIMATTER", "PURCHASE", 1, price, price, now)
        ship.origin, ship.location, ship.destination, ship.departure, ship.arrival = origin, dest, dest, now, now
        ship.cooldown_total, ship.cooldown_until = self.jump_cooldown, now + timedelta(seconds=self.jump_cooldown)
        self.jumps.append((ship.symbol, origin, dest))
        return _ok({"nav": self._nav_json(ship), "cooldown": self._cooldown_json(ship), "transaction": transaction,
                    "agent": self._agent_json()})


def _gate_checks(origin, dest) -> list[tuple]:
    """`_refusal` checks of a jump from the waypoint `origin` to `dest`, as the real API's error codes."""
    gate = origin is not None and origin.type == "JUMP_GATE"
    linked = gate and dest is not None and dest.symbol in origin.connections
    return [(not gate, 400, 4254, "the ship is not at a jump gate"),
            (gate and _under_construction(origin), 400, 4256, "the origin gate is under construction"),
            (not linked, 400, 4255, "the destination is not connected to this gate"),
            (linked and _under_construction(dest), 400, 4262, "the destination gate is under construction")]
