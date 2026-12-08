import random
import string

import httpx
from httpx import HTTPStatusError, Limits

from client.agent import Agent
from client.contracts import Contracts
from client.fleet import Fleet
from client.httpx_wrapping.internal_client import InternalClient
from client.scheduler import ApiScheduler
from client.systems import Systems
from models.agents.responses.register_agent_response import RegisterAgentResponse

API_BASE_URL: str = "https://api.spacetraders.io/v2"


class Client:
    _client: InternalClient
    agent: Agent
    contracts: Contracts
    systems: Systems
    fleet: Fleet

    @staticmethod
    async def get_client(auth_token: str = None, faction: str = "COSMIC", agent_symbol: str = None,
                         account_token: str = None, transport: httpx.AsyncBaseTransport = None,
                         scheduler: ApiScheduler = None):
        """
        :param auth_token: An existing agent token. If valid it is used as is.
        :param account_token: SpaceTraders account token, required by the API to register a new agent
            when auth_token is missing or invalid.
        :param transport: Optional httpx transport override (used by tests).
        :param scheduler: Shared rate-limit scheduler. The limit is per IP, so pass the same scheduler to every
            client in the process. Without one, requests are not throttled.
        """
        internal_client = InternalClient(httpx.AsyncClient(base_url=API_BASE_URL, limits=Limits(max_connections=10),
                                                           transport=transport), scheduler)
        client = Client(internal_client, Agent(internal_client), Contracts(internal_client), Fleet(internal_client),
                        Systems(internal_client))
        if not await client.is_valid_auth_token(auth_token):
            await client._register(agent_symbol or Client.random_string_generator(14), faction, account_token)
        return client

    async def _register(self, agent_symbol: str, faction: str, account_token: str | None) -> None:
        """Register a new agent. That requires the account token as the Bearer token; the agent token replaces it."""
        if account_token is not None:
            self._client.set_auth_token(account_token)
        else:
            self._client.clear_auth_token()
        await self.initialize_agent(agent_symbol, faction)

    def __init__(self, internal_client: InternalClient, agent: Agent, contracts: Contracts, fleet: Fleet,
                 systems: Systems):
        self._client = internal_client
        self.agent = agent
        self.contracts = contracts
        self.fleet = fleet
        self.systems = systems

    async def initialize_agent(self, agent_symbol, faction) -> str:
        """

        :param agent_symbol:
        :param faction:
        :return: The auth token
        """
        response: RegisterAgentResponse = await self.agent.register_agent(agent_symbol, faction)
        self._client.set_auth_token(response.token)
        return response.token

    async def is_valid_auth_token(self, auth_token):
        """Whether the token is accepted (it is set either way). A 401 means invalid; other errors propagate."""
        if auth_token is None:
            return False
        self._client.set_auth_token(auth_token)
        try:
            await self.agent.get_my_agent()
        except HTTPStatusError as error:
            if error.response.status_code == 401:
                return False
            raise
        return True

    @staticmethod
    def random_string_generator(str_size):
        chars = string.ascii_letters
        return ''.join(random.choice(chars) for _ in range(str_size))
