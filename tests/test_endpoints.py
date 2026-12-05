"""Every wrapper method sends the method, path and body the API spec documents, and every spec operation has one."""

import json
import re
from pathlib import Path

import httpx
import pytest

from client.client import Client
from client.errors import ApiError
from client.httpx_wrapping.internal_client import InternalClient
from models import api

SPEC = json.loads((Path(__file__).parent.parent / "spec" / "openapi.json").read_text())

# Operations a request/response client cannot offer: the departure-events feed is a socket.io stream.
NOT_WRAPPED = {"websocket-departure-events"}

SURVEY = api.Survey(signature="SIG", symbol="X1-A-B", deposits=[], expiration="2030-01-01T00:00:00Z", size="SMALL")

# (call, method, path template filled in, JSON body or None)
CASES = [
    # Global / Data
    (lambda c: c.server.get_status(), "GET", "/", None),
    (lambda c: c.server.get_error_codes(), "GET", "/error-codes", None),
    (lambda c: c.server.get_supply_chain(), "GET", "/market/supply-chain", None),
    # Agents / Accounts
    (lambda c: c.agent.register_agent("BADGER", "COSMIC"), "POST", "/register",
     {"symbol": "BADGER", "faction": "COSMIC"}),
    (lambda c: c.agent.get_my_agent(), "GET", "/my/agent", None),
    (lambda c: c.agent.get_my_agent_events(), "GET", "/my/agent/events", None),
    (lambda c: c.agent.get_my_account(), "GET", "/my/account", None),
    (lambda c: c.agent.list_agents(), "GET", "/agents", None),
    (lambda c: c.agent.get_agent("BADGER"), "GET", "/agents/BADGER", None),
    # Factions
    (lambda c: c.factions.list_factions(), "GET", "/factions", None),
    (lambda c: c.factions.get_faction("COSMIC"), "GET", "/factions/COSMIC", None),
    (lambda c: c.factions.get_my_factions(), "GET", "/my/factions", None),
    # Contracts
    (lambda c: c.contracts.list_contracts(), "GET", "/my/contracts", None),
    (lambda c: c.contracts.get_contract("C1"), "GET", "/my/contracts/C1", None),
    (lambda c: c.contracts.accept_contract("C1"), "POST", "/my/contracts/C1/accept", None),
    (lambda c: c.contracts.deliver_contract("C1", "S-1", "IRON_ORE", 5), "POST", "/my/contracts/C1/deliver",
     {"shipSymbol": "S-1", "tradeSymbol": "IRON_ORE", "units": 5}),
    (lambda c: c.contracts.fulfill_contract("C1"), "POST", "/my/contracts/C1/fulfill", None),
    (lambda c: c.contracts.negotiate_contract("S-1"), "POST", "/my/ships/S-1/negotiate/contract", None),
    # Systems
    (lambda c: c.systems.list_systems(), "GET", "/systems", None),
    (lambda c: c.systems.get_system("X1"), "GET", "/systems/X1", None),
    (lambda c: c.systems.list_waypoints("X1"), "GET", "/systems/X1/waypoints", None),
    (lambda c: c.systems.get_waypoint("X1", "X1-A"), "GET", "/systems/X1/waypoints/X1-A", None),
    (lambda c: c.systems.get_market("X1", "X1-A"), "GET", "/systems/X1/waypoints/X1-A/market", None),
    (lambda c: c.systems.get_shipyard("X1", "X1-A"), "GET", "/systems/X1/waypoints/X1-A/shipyard", None),
    (lambda c: c.systems.get_jump_gate("X1", "X1-A"), "GET", "/systems/X1/waypoints/X1-A/jump-gate", None),
    (lambda c: c.systems.get_construction("X1", "X1-A"), "GET", "/systems/X1/waypoints/X1-A/construction", None),
    (lambda c: c.systems.supply_construction("X1", "X1-A", "S-1", "FAB_MATS", 3), "POST",
     "/systems/X1/waypoints/X1-A/construction/supply", {"shipSymbol": "S-1", "tradeSymbol": "FAB_MATS", "units": 3}),
    # Fleet
    (lambda c: c.fleet.list_ships(), "GET", "/my/ships", None),
    (lambda c: c.fleet.purchase_ship("SHIP_PROBE", "X1-A"), "POST", "/my/ships",
     {"shipType": "SHIP_PROBE", "waypointSymbol": "X1-A"}),
    (lambda c: c.fleet.get_ship("S-1"), "GET", "/my/ships/S-1", None),
    (lambda c: c.fleet.orbit("S-1"), "POST", "/my/ships/S-1/orbit", None),
    (lambda c: c.fleet.dock("S-1"), "POST", "/my/ships/S-1/dock", None),
    (lambda c: c.fleet.navigate("S-1", "X1-B"), "POST", "/my/ships/S-1/navigate", {"waypointSymbol": "X1-B"}),
    (lambda c: c.fleet.warp("S-1", "X2-B"), "POST", "/my/ships/S-1/warp", {"waypointSymbol": "X2-B"}),
    (lambda c: c.fleet.jump("S-1", "X2-G"), "POST", "/my/ships/S-1/jump", {"waypointSymbol": "X2-G"}),
    (lambda c: c.fleet.get_nav("S-1"), "GET", "/my/ships/S-1/nav", None),
    (lambda c: c.fleet.set_flight_mode("S-1", "DRIFT"), "PATCH", "/my/ships/S-1/nav", {"flightMode": "DRIFT"}),
    (lambda c: c.fleet.refuel("S-1"), "POST", "/my/ships/S-1/refuel", {}),
    (lambda c: c.fleet.refuel("S-1", units=10, from_cargo=True), "POST", "/my/ships/S-1/refuel",
     {"units": 10, "fromCargo": True}),
    (lambda c: c.fleet.get_cooldown("S-1"), "GET", "/my/ships/S-1/cooldown", None),
    (lambda c: c.fleet.get_cargo("S-1"), "GET", "/my/ships/S-1/cargo", None),
    (lambda c: c.fleet.purchase_cargo("S-1", "FUEL", 2), "POST", "/my/ships/S-1/purchase",
     {"symbol": "FUEL", "units": 2}),
    (lambda c: c.fleet.sell_cargo("S-1", "IRON_ORE", 2), "POST", "/my/ships/S-1/sell",
     {"symbol": "IRON_ORE", "units": 2}),
    (lambda c: c.fleet.jettison("S-1", "ICE_WATER", 2), "POST", "/my/ships/S-1/jettison",
     {"symbol": "ICE_WATER", "units": 2}),
    (lambda c: c.fleet.transfer_cargo("S-1", "S-2", "IRON_ORE", 2), "POST", "/my/ships/S-1/transfer",
     {"tradeSymbol": "IRON_ORE", "units": 2, "shipSymbol": "S-2"}),
    (lambda c: c.fleet.create_survey("S-1"), "POST", "/my/ships/S-1/survey", None),
    (lambda c: c.fleet.extract("S-1"), "POST", "/my/ships/S-1/extract", None),
    (lambda c: c.fleet.extract("S-1", SURVEY), "POST", "/my/ships/S-1/extract/survey",
     SURVEY.model_dump(mode="json", exclude_none=True)),
    (lambda c: c.fleet.siphon("S-1"), "POST", "/my/ships/S-1/siphon", None),
    (lambda c: c.fleet.refine("S-1", "IRON"), "POST", "/my/ships/S-1/refine", {"produce": "IRON"}),
    (lambda c: c.fleet.create_chart("S-1"), "POST", "/my/ships/S-1/chart", None),
    (lambda c: c.fleet.scan_systems("S-1"), "POST", "/my/ships/S-1/scan/systems", None),
    (lambda c: c.fleet.scan_waypoints("S-1"), "POST", "/my/ships/S-1/scan/waypoints", None),
    (lambda c: c.fleet.scan_ships("S-1"), "POST", "/my/ships/S-1/scan/ships", None),
    (lambda c: c.fleet.get_mounts("S-1"), "GET", "/my/ships/S-1/mounts", None),
    (lambda c: c.fleet.install_mount("S-1", "MOUNT_MINING_LASER_I"), "POST", "/my/ships/S-1/mounts/install",
     {"symbol": "MOUNT_MINING_LASER_I"}),
    (lambda c: c.fleet.remove_mount("S-1", "MOUNT_MINING_LASER_I"), "POST", "/my/ships/S-1/mounts/remove",
     {"symbol": "MOUNT_MINING_LASER_I"}),
    (lambda c: c.fleet.get_modules("S-1"), "GET", "/my/ships/S-1/modules", None),
    (lambda c: c.fleet.install_module("S-1", "MODULE_CARGO_HOLD_I"), "POST", "/my/ships/S-1/modules/install",
     {"symbol": "MODULE_CARGO_HOLD_I"}),
    (lambda c: c.fleet.remove_module("S-1", "MODULE_CARGO_HOLD_I"), "POST", "/my/ships/S-1/modules/remove",
     {"symbol": "MODULE_CARGO_HOLD_I"}),
    (lambda c: c.fleet.get_repair_price("S-1"), "GET", "/my/ships/S-1/repair", None),
    (lambda c: c.fleet.repair("S-1"), "POST", "/my/ships/S-1/repair", None),
    (lambda c: c.fleet.get_scrap_price("S-1"), "GET", "/my/ships/S-1/scrap", None),
    (lambda c: c.fleet.scrap("S-1"), "POST", "/my/ships/S-1/scrap", None),
]


def recording_client(seen: list) -> Client:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        seen.append((request.method, request.url.path.removeprefix("/v2"), body))
        # Fail every call: only the request matters here, and it saves building a valid response per endpoint.
        return httpx.Response(418, json={"error": {"code": 0, "message": "recorded"}})

    http = httpx.AsyncClient(base_url="https://example.test/v2", transport=httpx.MockTransport(handler))
    return Client(InternalClient(http, max_retries=0))


@pytest.mark.parametrize("call, method, path, body", CASES)
async def test_request_shape(call, method, path, body):
    seen = []
    with pytest.raises(ApiError):
        await call(recording_client(seen))
    assert seen == [(method, path, body)]


def spec_operations() -> dict[tuple[str, str], str]:
    return {(method.upper(), path): op["operationId"]
            for path, ops in SPEC["paths"].items()
            for method, op in ops.items() if method in ("get", "post", "patch", "put", "delete")}


def test_every_spec_operation_is_wrapped():
    covered = set()
    for _, method, path, _ in CASES:
        for (spec_method, template), op_id in spec_operations().items():
            pattern = "^" + re.sub(r"\{[^}]+}", "[^/]+", template) + "$"
            if spec_method == method and re.match(pattern, path):
                covered.add(op_id)
    missing = set(spec_operations().values()) - covered - NOT_WRAPPED
    assert not missing, f"Spec operations without a wrapper: {sorted(missing)}"


async def test_cooldown_none_when_ship_has_no_cooldown():
    http = httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(
        lambda request: httpx.Response(204)))
    assert await Client(InternalClient(http)).fleet.get_cooldown("S-1") is None


async def test_list_waypoints_sends_filters():
    seen = []

    def handler(request):
        seen.append(request.url.params.multi_items())
        return httpx.Response(200, json={"data": [], "meta": {"total": 0, "page": 1, "limit": 20}})

    http = httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(handler))
    systems = Client(InternalClient(http)).systems
    await systems.list_waypoints("X1", type=api.WaypointType.PLANET, traits=[api.WaypointTraitSymbol.MARKETPLACE,
                                                                             "SHIPYARD"])
    await systems.list_waypoints("X1", traits=api.WaypointTraitSymbol.MARKETPLACE)
    assert seen[0][:3] == [("type", "PLANET"), ("traits", "MARKETPLACE"), ("traits", "SHIPYARD")]
    assert seen[1][:1] == [("traits", "MARKETPLACE")]


def test_request_models_reject_invalid_input():
    with pytest.raises(ValueError):
        api.RegisterRequest(symbol="x", faction="COSMIC")  # symbol must be 3-14 characters
    with pytest.raises(ValueError):
        api.SellCargoRequest(symbol="NOT_A_GOOD", units=1)
