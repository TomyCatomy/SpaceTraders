import httpx
import pytest

from client.agent import Agent
from client.client import Client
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
