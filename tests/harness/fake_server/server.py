"""FakeServer: routes requests to the endpoints."""
import json
import re
from typing import Callable

import httpx

from harness.fake_server.responses import _error, _ok, _page
from harness.fake_server.scrap import _Scrapping


class FakeServer(_Scrapping):
    """In-memory SpaceTraders (see the package docstring): serves the routes as an httpx transport."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        self._advance()
        path = request.url.path.removeprefix("/v2")
        self.calls.append(f"{request.method} {path}")
        if self.on_request is not None:
            self.on_request(self.calls[-1])
        body = json.loads(request.content) if request.content else {}
        for route in (self._fleet_route, self._ship_route, self._contract_route, self._supply_route,
                      self._system_route):
            response = route(request, path, body)
            if response is not None:
                return response
        return _error(404, 0, f"fake server has no route for {request.method} {path}")

    def _fleet_route(self, request: httpx.Request, path: str, body: dict) -> httpx.Response | None:
        """The agent (and registering one), the ship list, buying a ship, the contract list."""
        lists = {"/my/ships": lambda: [self._ship_json(ship) for ship in self.ships.values()],
                 "/my/contracts": lambda: [self._contract_json(c) for c in self.contracts.values()]}
        if request.method == "GET" and path == "/my/agent":
            return _ok(self._agent_json())
        if request.method == "POST" and path == "/register":
            return self._register(request, body)
        if request.method == "GET" and path == "/market/supply-chain":
            return self._supply_chain(request.url.params)
        if request.method == "GET" and path in lists:
            return _page(request.url.params, lists[path]())
        return self._purchase_ship(body) if request.method == "POST" and path == "/my/ships" else None

    def _ship_route(self, request: httpx.Request, path: str, body: dict) -> httpx.Response | None:
        handler, match = _match(self._routes(), request.method, path)
        if handler is None:
            return None
        ship = self.ships.get(match.group(1))
        return _error(404, 3000, "ship not found") if ship is None else handler(ship, body)

    def _contract_route(self, request: httpx.Request, path: str, body: dict) -> httpx.Response | None:
        handler, match = _match(self._contract_routes(), request.method, path)
        if handler is None:
            return None
        contract = self.contracts.get(match.group(1))
        return _error(404, 4506, "contract not found") if contract is None else handler(contract, body)

    def _system_route(self, request: httpx.Request, path: str, body: dict) -> httpx.Response | None:
        handler, match = _match(self._system_routes(), request.method, path)
        if handler is None:
            return None
        if match.group(1) not in self._systems():
            return _error(404, 0, "system not found")
        return handler(request.url.params, *match.groups()[1:] or match.groups())

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def _routes(self):
        ship = r"/my/ships/([^/]+)"
        return [
            ("GET", ship, lambda s, b: _ok(self._ship_json(s))),
            ("POST", ship + "/orbit", self._orbit),
            ("POST", ship + "/dock", self._dock),
            ("POST", ship + "/navigate", self._navigate),
            ("POST", ship + "/jump", self._jump),
            ("PATCH", ship + "/nav", self._set_flight_mode),
            ("POST", ship + "/refuel", self._refuel),
            ("GET", ship + "/cargo", lambda s, b: _ok(self._cargo_json(s))),
            ("POST", ship + "/purchase", self._purchase),
            ("POST", ship + "/sell", self._sell),
            ("POST", ship + "/negotiate/contract", self._negotiate),
            ("POST", ship + "/survey", self._survey),
            ("POST", ship + "/extract", self._extract),
            ("POST", ship + "/extract/survey", self._extract_with_survey),
            ("POST", ship + "/siphon", self._siphon),
            ("POST", ship + "/transfer", self._transfer),
            ("POST", ship + "/jettison", self._jettison),
            ("GET", ship + "/cooldown", self._cooldown),
            ("GET", ship + "/scrap", self._scrap_quote),
            ("POST", ship + "/scrap", self._scrap),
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
            ("GET", waypoints + r"/([^/]+)", self._get_waypoint),
            ("GET", waypoints + r"/([^/]+)/market", self._market),
            ("GET", waypoints + r"/([^/]+)/shipyard", self._shipyard),
            ("GET", waypoints + r"/([^/]+)/jump-gate", self._jump_gate),
            ("GET", waypoints + r"/([^/]+)/construction", self._construction),
        ]


def _match(routes: list, method: str, path: str) -> tuple[Callable | None, re.Match | None]:
    """The handler of the first route matching `method` and `path`, and the match."""
    for route_method, pattern, handler in routes:
        match = re.fullmatch(pattern, path)
        if match and route_method == method:
            return handler, match
    return None, None
