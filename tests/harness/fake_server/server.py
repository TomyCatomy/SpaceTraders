"""FakeServer: routes requests to the endpoints."""
import json
import re

import httpx

from harness.fake_server.contracts import _Contracts
from harness.fake_server.responses import _error, _ok, _page


class FakeServer(_Contracts):
    """In-memory SpaceTraders (see the package docstring): serves the routes as an httpx transport."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        self._advance()
        path = request.url.path.removeprefix("/v2")
        self.calls.append(f"{request.method} {path}")
        if self.on_request is not None:
            self.on_request(self.calls[-1])
        body = json.loads(request.content) if request.content else {}
        if request.method == "GET" and path == "/my/agent":
            return _ok(self._agent_json())
        if request.method == "GET" and path == "/my/ships":
            return _page(request.url.params, [self._ship_json(s) for s in self.ships.values()])
        if request.method == "POST" and path == "/my/ships":
            return self._purchase_ship(body)
        for method, pattern, handler in self._routes():
            match = re.fullmatch(pattern, path)
            if match and method == request.method:
                ship = self.ships.get(match.group(1))
                if ship is None:
                    return _error(404, 3000, "ship not found")
                return handler(ship, body)
        for method, pattern, handler in self._contract_routes():
            match = re.fullmatch(pattern, path)
            if match and method == request.method:
                contract = self.contracts.get(match.group(1))
                if contract is None:
                    return _error(404, 4506, "contract not found")
                return handler(contract, body)
        if request.method == "GET" and path == "/my/contracts":
            return _page(request.url.params, [self._contract_json(c) for c in self.contracts.values()])
        for method, pattern, handler in self._system_routes():
            match = re.fullmatch(pattern, path)
            if match and method == request.method:
                if match.group(1) != self.system:
                    return _error(404, 0, "system not found")
                return handler(request.url.params, *match.groups()[1:])
        return _error(404, 0, f"fake server has no route for {request.method} {path}")

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def _routes(self):
        ship = r"/my/ships/([^/]+)"
        return [
            ("GET", ship, lambda s, b: _ok(self._ship_json(s))),
            ("POST", ship + "/orbit", self._orbit),
            ("POST", ship + "/dock", self._dock),
            ("POST", ship + "/navigate", self._navigate),
            ("PATCH", ship + "/nav", self._set_flight_mode),
            ("POST", ship + "/refuel", self._refuel),
            ("GET", ship + "/cargo", lambda s, b: _ok(self._cargo_json(s))),
            ("POST", ship + "/purchase", self._purchase),
            ("POST", ship + "/sell", self._sell),
            ("POST", ship + "/negotiate/contract", self._negotiate),
            ("POST", ship + "/survey", self._survey),
            ("POST", ship + "/extract", self._extract),
            ("POST", ship + "/extract/survey", self._extract_with_survey),
            ("POST", ship + "/transfer", self._transfer),
            ("POST", ship + "/jettison", self._jettison),
            ("GET", ship + "/cooldown", self._cooldown),
        ]

    def _contract_routes(self):
        contract = r"/my/contracts/([^/]+)"
        return [
            ("GET", contract, lambda c, b: _ok(self._contract_json(c))),
            ("POST", contract + "/accept", self._accept),
            ("POST", contract + "/deliver", self._deliver),
            ("POST", contract + "/fulfill", self._fulfill),
        ]

    def _system_routes(self):
        waypoints = r"/systems/([^/]+)/waypoints"
        return [
            ("GET", waypoints, self._list_waypoints),
            ("GET", waypoints + r"/([^/]+)/market", self._market),
            ("GET", waypoints + r"/([^/]+)/shipyard", self._shipyard),
        ]
