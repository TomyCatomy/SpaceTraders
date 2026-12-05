import httpx
import pytest

from client.agent import Agent
from client.client import Client
from client.errors import ApiError
from client.httpx_wrapping.internal_client import InternalClient

AGENT_JSON = {
    "accountId": "a",
    "symbol": "TESTER",
    "headquarters": "X1-AA-1",
    "credits": 100,
    "startingFaction": "COSMIC",
    "shipCount": 1,
}

REGISTER_JSON = {
    "token": "agent-token",
    "agent": AGENT_JSON,
    "faction": {"symbol": "COSMIC", "name": "Cosmic", "description": "d", "traits": [], "isRecruiting": True},
    "contract": {
        "id": "c1", "factionSymbol": "COSMIC", "type": "PROCUREMENT",
        "terms": {"deadline": "2030-01-01T00:00:00Z", "payment": {"onAccepted": 1, "onFulfilled": 2}, "deliver": []},
        "accepted": False, "fulfilled": False, "expiration": "2030-01-01T00:00:00Z",
        "deadlineToAccept": "2030-01-01T00:00:00Z",
    },
    "ships": [],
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
    return Client(InternalClient(http))


async def test_is_valid_auth_token_none_is_invalid():
    assert await make_client(200).is_valid_auth_token(None) is False


async def test_is_valid_auth_token_accepts_valid_token():
    client = make_client(200)
    assert await client.is_valid_auth_token("tok") is True
    assert client.token == "tok"


async def test_is_valid_auth_token_rejects_401():
    client = make_client(401)
    assert await client.is_valid_auth_token("tok") is False
    assert client.token is None


async def test_is_valid_auth_token_reraises_other_errors():
    with pytest.raises(ApiError):
        await make_client(500).is_valid_auth_token("tok")


def test_random_string_generator_length_and_charset():
    value = Client.random_string_generator(14)
    assert len(value) == 14
    assert value.isalpha()


def registering_handler(seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.headers.get("Authorization")))
        if request.url.path.endswith("/my/agent"):
            return httpx.Response(401, json={"error": {"code": 4100, "message": "bad token"}})
        return httpx.Response(201, json={"data": REGISTER_JSON})

    return handler


async def test_get_client_registers_with_account_token_then_uses_agent_token():
    seen = []
    client = await Client.get_client(auth_token="stale", account_token="acct", faction="COSMIC",
                                     agent_symbol="NEWAGENT", transport=httpx.MockTransport(registering_handler(seen)),
                                     max_requests_per_second=None)

    assert seen == [("/v2/my/agent", "Bearer stale"), ("/v2/register", "Bearer acct")]
    assert client.token == "agent-token"
    assert client.registration.agent.symbol == "TESTER"
    await client.aclose()


async def test_get_client_sends_agent_symbol_and_faction():
    bodies = []

    def handler(request):
        if request.url.path.endswith("/register"):
            bodies.append(request.read())
        return registering_handler([])(request)

    async with await Client.get_client(account_token="acct", faction="VOID", agent_symbol="NEWAGENT",
                                       transport=httpx.MockTransport(handler), max_requests_per_second=None):
        pass
    assert bodies == [b'{"symbol":"NEWAGENT","faction":"VOID"}']


@pytest.mark.parametrize("kwargs, missing", [
    ({"faction": "COSMIC"}, "account_token"),
    ({"account_token": "acct"}, "faction"),
    ({}, "account_token and faction"),
])
async def test_get_client_without_registration_details_raises(kwargs, missing):
    seen = []
    with pytest.raises(ValueError, match=missing):
        await Client.get_client(**kwargs, transport=httpx.MockTransport(registering_handler(seen)),
                                max_requests_per_second=None)
    assert seen == []


async def test_get_client_valid_agent_token_skips_registration():
    paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json={"data": AGENT_JSON})

    async with await Client.get_client(auth_token="good", transport=httpx.MockTransport(handler)) as client:
        assert client.token == "good"
        assert client.registration is None
    assert paths == ["/v2/my/agent"]
