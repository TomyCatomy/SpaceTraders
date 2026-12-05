import random
import string

import httpx
from httpx import AsyncClient, Limits

from client.agent import Agent
from client.contracts import Contracts
from client.errors import ApiError
from client.factions import Factions
from client.fleet import Fleet
from client.httpx_wrapping.internal_client import InternalClient
from client.httpx_wrapping.rate_limit_transport import DEFAULT_MAX_PER_SECOND, RateLimitTransport
from client.server import Server
from client.systems import Systems
from models import api

API_BASE_URL: str = "https://api.spacetraders.io/v2"


class Client:
    """Entry point. Build one with ``await Client.get_client(...)``; close it with ``await client.aclose()``
    or use it as ``async with``."""

    _client: InternalClient
    agent: Agent
    contracts: Contracts
    factions: Factions
    fleet: Fleet
    systems: Systems
    server: Server
    registration: api.RegisterResponse | None
    """The full registration response when ``get_client`` registered a new agent, else ``None``."""

    @staticmethod
    async def get_client(auth_token: str | None = None, faction: api.FactionSymbol | str | None = None,
                         agent_symbol: str | None = None, account_token: str | None = None,
                         transport: httpx.AsyncBaseTransport | None = None,
                         max_requests_per_second: float | None = DEFAULT_MAX_PER_SECOND,
                         base_url: str = API_BASE_URL) -> "Client":
        """
        :param auth_token: An existing agent token. If the API accepts it, it is used as is.
        :param faction: Starting faction, needed only when a new agent has to be registered.
        :param agent_symbol: Symbol for a newly registered agent (3-14 characters). Random when omitted.
        :param account_token: SpaceTraders account token. The API requires it to register a new agent, which happens
            when ``auth_token`` is missing or rejected. Read the new agent token from ``client.token`` and keep it:
            without it, the next run registers yet another agent.
        :param transport: Optional httpx transport (used by tests).
        :param max_requests_per_second: Client-side throttle; the API allows 2 per second. ``None`` disables it.
            Requests answered with 429 are retried after the server's ``Retry-After`` either way.
        :raises ValueError: when a new agent must be registered but ``account_token`` or ``faction`` is missing.
        """
        if max_requests_per_second is not None:
            transport = RateLimitTransport(transport, max_requests_per_second)
        httpx_client = AsyncClient(base_url=base_url, limits=Limits(max_connections=10), transport=transport)
        client = Client(InternalClient(httpx_client))

        try:
            if not await client.is_valid_auth_token(auth_token):
                if account_token is None or faction is None:
                    missing = " and ".join(name for name, value in
                                           (("account_token", account_token), ("faction", faction)) if value is None)
                    reason = "No agent token was given" if auth_token is None else "The agent token was rejected"
                    raise ValueError(f"{reason}, and registering a new agent needs {missing}.")
                # Registering requires the account token; the new agent token replaces it afterwards.
                client._client.set_auth_token(account_token)
                await client.initialize_agent(agent_symbol or Client.random_string_generator(14), faction)
        except BaseException:
            await client.aclose()
            raise

        return client

    def __init__(self, internal_client: InternalClient):
        self._client = internal_client
        self.agent = Agent(internal_client)
        self.contracts = Contracts(internal_client)
        self.factions = Factions(internal_client)
        self.fleet = Fleet(internal_client)
        self.systems = Systems(internal_client)
        self.server = Server(internal_client)
        self.registration = None

    @property
    def token(self) -> str | None:
        """The agent token in use. Save it after a registration to reuse the agent."""
        return self._client.token

    async def initialize_agent(self, agent_symbol: str, faction: api.FactionSymbol | str) -> str:
        """Register a new agent and switch to its token.

        :return: The new agent token
        """
        self.registration = await self.agent.register_agent(agent_symbol, faction)
        self._client.set_auth_token(self.registration.token)
        return self.registration.token

    async def is_valid_auth_token(self, auth_token: str | None) -> bool:
        if auth_token is None:
            return False

        self._client.set_auth_token(auth_token)
        try:
            await self.agent.get_my_agent()
            return True
        except ApiError as error:
            if error.status_code == 401:
                self._client.clear_auth_token()
                return False
            raise

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> "Client":
        return self

    async def __aexit__(self, *args) -> None:
        await self.aclose()

    @staticmethod
    def random_string_generator(str_size: int) -> str:
        chars = string.ascii_letters
        return "".join(random.choice(chars) for _ in range(str_size))
