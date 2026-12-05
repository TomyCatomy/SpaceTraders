from client.httpx_wrapping.internal_client import InternalClient
from models import api


class Agent:
    """Agents and Accounts endpoints."""

    def __init__(self, client: InternalClient):
        self._client = client

    async def register_agent(self, symbol: str, faction: api.FactionSymbol | str) -> api.RegisterResponse:
        """Register a new agent. Needs an account token, not an agent token. The response holds the new agent token."""
        req = api.RegisterRequest(symbol=symbol, faction=faction)
        return await self._client.post(api.RegisterResponse, "/register", req)

    async def get_my_agent(self) -> api.Agent:
        return await self._client.get(api.Agent, "/my/agent")

    async def get_my_agent_events(self) -> list[api.AgentEvent]:
        return await self._client.get(list[api.AgentEvent], "/my/agent/events")

    async def get_my_account(self) -> api.GetMyAccountResponseAccount:
        response = await self._client.get(api.GetMyAccountResponse, "/my/account")
        return response.account

    async def list_agents(self, count: int | None = None) -> list[api.PublicAgent]:
        return await self._client.get_paginated_list(api.PublicAgent, "/agents", max_count=count)

    async def get_agent(self, agent_symbol: str) -> api.PublicAgent:
        return await self._client.get(api.PublicAgent, f"/agents/{agent_symbol}")
