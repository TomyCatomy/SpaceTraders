"""The HTTP connection pool, replaced when it stops handing out connections.

httpcore (1.0.9) never frees a proxy tunnel whose TLS handshake failed: after `max_connections` of those (e.g. a
network outage) every request ends in PoolTimeout until the process restarts. A PoolTimeout means the request was
never sent, so it is safe to send it again on a new pool."""
import asyncio
import logging
from collections import Counter
from collections.abc import Callable

import httpx

log = logging.getLogger(__name__)


def http_client(base_url: str, transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """An HTTP client for the game API. The pool has room for a burst of the rate limit's requests."""
    return httpx.AsyncClient(base_url=base_url, transport=transport, limits=httpx.Limits(max_connections=20),
                             timeout=httpx.Timeout(10.0, pool=15.0))


class Connection:
    def __init__(self, client: httpx.AsyncClient, renew: Callable[[], httpx.AsyncClient] | None = None):
        """:param renew: Makes a client like `client`; without it a PoolTimeout is only raised."""
        self.client, self._renew = client, renew
        self._sending: Counter[httpx.AsyncClient] = Counter()
        self._closing: set[asyncio.Task] = set()

    async def send(self, request: httpx.Request) -> httpx.Response:
        client = self.client
        try:
            return await self._send_on(client, request)
        except httpx.PoolTimeout:
            if self._renew is None:
                raise
            self._replace(client)
            return await self._send_on(self.client, request)

    async def _send_on(self, client: httpx.AsyncClient, request: httpx.Request) -> httpx.Response:
        self._sending[client] += 1
        try:
            return await client.send(request)
        finally:
            self._sending[client] -= 1
            self._retire(client)

    async def aclose(self) -> None:
        await self.client.aclose()

    def _replace(self, stuck: httpx.AsyncClient) -> None:
        if stuck is not self.client:
            return  # another request has replaced it already
        log.warning("no free connection: starting a new connection pool")
        self.client = self._renew()
        self.client.auth = stuck.auth
        self._retire(stuck)

    def _retire(self, client: httpx.AsyncClient) -> None:
        """Close a replaced client once nothing is being sent on it."""
        if client is self.client or self._sending[client]:
            return
        del self._sending[client]
        task = asyncio.create_task(client.aclose())
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)
