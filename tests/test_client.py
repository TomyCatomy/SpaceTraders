import httpx
import pytest

from client.agent import Agent
from client.client import Client
from client.fleet import Fleet
from client.httpx_wrapping.internal_client import InternalClient

AGENT_JSON = {
    "accountId": "a",
    "symbol": "TESTER",
    "headquarters": "X1-AA-1",
    "credits": 100,
    "startingFaction": "COSMIC",
    "shipCount": 1,
}


def make_agent_api(handler) -> Agent:
    http = httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(handler))
    return Agent(InternalClient(http))


async def test_get_my_agent_parses_response():
    agent = make_agent_api(lambda request: httpx.Response(200, json={"data": AGENT_JSON}))
    result = await agent.get_my_agent()
    assert result.symbol == "TESTER"
    assert result.credits == 100


def make_client(status: int) -> Client:
    http = httpx.AsyncClient(
        base_url="https://example.test",
        transport=httpx.MockTransport(lambda request: httpx.Response(status, json={"data": AGENT_JSON})),
    )
    internal = InternalClient(http)
    return Client(internal, Agent(internal), None, None, None)


async def test_is_valid_auth_token_none_is_invalid():
    assert await make_client(200).is_valid_auth_token(None) is False


async def test_is_valid_auth_token_accepts_valid_token():
    assert await make_client(200).is_valid_auth_token("tok") is True


async def test_is_valid_auth_token_rejects_401():
    assert await make_client(401).is_valid_auth_token("tok") is False


async def test_is_valid_auth_token_reraises_other_errors():
    with pytest.raises(httpx.HTTPStatusError):
        await make_client(500).is_valid_auth_token("tok")


def test_random_string_generator_length_and_charset():
    value = Client.random_string_generator(14)
    assert len(value) == 14
    assert value.isalpha()


async def test_get_client_registers_with_account_token_then_uses_agent_token(monkeypatch):
    from models.agents.responses.register_agent_response import RegisterAgentResponse

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.headers.get("Authorization")))
        return httpx.Response(401 if request.url.path.endswith("/my/agent") else 201,
                              json={"data": AGENT_JSON})

    monkeypatch.setattr(RegisterAgentResponse, "model_validate", classmethod(
        lambda cls, data: type("R", (), {"token": "agent-token"})()))
    client = await Client.get_client(auth_token="stale", account_token="acct", transport=httpx.MockTransport(handler))

    assert seen[0] == ("/v2/my/agent", "Bearer stale")
    assert seen[1] == ("/v2/register", "Bearer acct")
    assert client._client._connection.client.auth is not None


async def test_get_client_valid_agent_token_skips_registration():
    paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json={"data": AGENT_JSON})

    await Client.get_client(auth_token="good", transport=httpx.MockTransport(handler))
    assert paths == ["/v2/my/agent"]


async def test_set_flight_mode_sends_a_patch():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.content))
        nav = {"systemSymbol": "X1-AA", "waypointSymbol": "X1-AA-1", "status": "IN_ORBIT", "flightMode": "DRIFT",
               "route": {"origin": {"symbol": "X1-AA-1", "type": "PLANET", "systemSymbol": "X1-AA", "x": 0, "y": 0},
                         "destination": {"symbol": "X1-AA-1", "type": "PLANET", "systemSymbol": "X1-AA", "x": 0,
                                         "y": 0},
                         "departureTime": "2026-01-01T00:00:00Z", "arrival": "2026-01-01T00:00:00Z"}}
        return httpx.Response(200, json={"data": {"nav": nav, "fuel": {"current": 1, "capacity": 2}, "events": []}})

    http = httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(handler))
    result = await Fleet(InternalClient(http)).set_flight_mode("SHIP-1", "DRIFT")
    assert result.nav.flightMode == "DRIFT"
    assert seen == [("PATCH", "/my/ships/SHIP-1/nav", b'{"flightMode":"DRIFT"}')]
