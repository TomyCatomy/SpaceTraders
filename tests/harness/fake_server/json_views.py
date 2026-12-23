"""The fake world as the API's JSON."""
import math

import httpx

from harness.fake_server.fakes import FakeContract, FakeShip, FakeWaypoint
from harness.fake_server.responses import _ok, _parts_json, _timestamp
from harness.fake_server.world import _World


class _Json(_World):
    """The world as the API's JSON."""

    @staticmethod
    def _traits(wp: FakeWaypoint) -> list[str]:
        return (["MARKETPLACE"] if wp.marketplace else []) + (["SHIPYARD"] if wp.shipyard else []) + wp.traits

    def _waypoint_json(self, wp: FakeWaypoint) -> dict:
        building = {"isUnderConstruction": any(done < req for req, done in wp.materials.values())}
        return {**self._route_waypoint(wp.symbol), "orbitals": [], **building,
                "traits": [{"symbol": t, "name": t.title(), "description": t} for t in self._traits(wp)]}

    def _route_waypoint(self, symbol: str) -> dict:
        wp = self.waypoints[symbol]
        return {"symbol": symbol, "type": wp.type, "systemSymbol": _system_of(symbol), "x": wp.x, "y": wp.y}

    def _nav_json(self, ship: FakeShip) -> dict:
        now = self.clock.now().isoformat()
        # In transit the real API names the destination, not where the ship left from.
        waypoint = ship.destination if ship.status == "IN_TRANSIT" else ship.location
        return {
            "systemSymbol": _system_of(waypoint),
            "waypointSymbol": waypoint,
            "route": {"origin": self._route_waypoint(ship.origin),
                      "destination": self._route_waypoint(ship.destination),
                      "departureTime": (ship.departure.isoformat() if ship.departure else now),
                      "arrival": (ship.arrival.isoformat() if ship.arrival else now)},
            "status": ship.status,
            "flightMode": ship.flight_mode,
        }

    def _fuel_json(self, ship: FakeShip) -> dict:
        return {"current": ship.fuel, "capacity": ship.fuel_capacity}

    def _agent_json(self) -> dict:
        return {"accountId": "acct", "symbol": self.agent_symbol, "headquarters": "X1-TEST-A1",
                "credits": self.credits, "startingFaction": self.faction, "shipCount": len(self.ships)}

    def _cargo_json(self, ship: FakeShip) -> dict:
        return {"capacity": ship.cargo_capacity, "units": ship.cargo_units,
                "inventory": [{"symbol": g, "name": g.title(), "description": g, "units": n}
                              for g, n in sorted(ship.cargo.items())]}

    def _contract_json(self, c: FakeContract) -> dict:
        return {"id": c.id, "factionSymbol": "COSMIC", "type": c.type,
                "terms": {"deadline": c.deadline.isoformat(),
                          "payment": {"onAccepted": c.on_accepted, "onFulfilled": c.on_fulfilled},
                          "deliver": [{"tradeSymbol": t.good, "destinationSymbol": t.destination,
                                       "unitsRequired": t.required, "unitsFulfilled": t.fulfilled}
                                      for t in c.terms]},
                "accepted": c.accepted, "fulfilled": c.fulfilled,
                "expiration": c.deadline_to_accept.isoformat(), "deadlineToAccept": c.deadline_to_accept.isoformat()}

    def _ship_json(self, ship: FakeShip) -> dict:
        return {
            "symbol": ship.symbol,
            "registration": {"name": ship.symbol, "factionSymbol": "COSMIC", "role": ship.role},
            "nav": self._nav_json(ship),
            "crew": {"current": 1, "required": 1, "capacity": 1, "rotation": "STRICT", "morale": 100, "wages": 0},
            **_parts_json(ship.frame, ship.reactor, ship.engine, ship.speed, ship.fuel_capacity, ship.mounts,
                          ship.modules),
            "cooldown": self._cooldown_json(ship),
            "cargo": self._cargo_json(ship),
            "fuel": self._fuel_json(ship),
        }

    def _cooldown(self, ship: FakeShip, body: dict) -> httpx.Response:
        if ship.cooldown_until is None or ship.cooldown_until <= self.clock.now():
            return httpx.Response(204)
        return _ok(self._cooldown_json(ship))

    def _cooldown_json(self, ship: FakeShip) -> dict:
        now = self.clock.now()
        if ship.cooldown_until is None or ship.cooldown_until <= now:
            return {"shipSymbol": ship.symbol, "totalSeconds": 0, "remainingSeconds": 0}
        return {"shipSymbol": ship.symbol, "totalSeconds": ship.cooldown_total,
                "remainingSeconds": math.ceil((ship.cooldown_until - now).total_seconds()),
                "expiration": _timestamp(ship.cooldown_until)}


def _system_of(waypoint: str) -> str:
    """X1-SYS-WP is in X1-SYS."""
    return "-".join(waypoint.split("-")[:2])
