"""A connection pool that stops handing out connections is replaced (client/httpx_wrapping/connection.py)."""
import asyncio

import httpx
import pytest

from client.httpx_wrapping.connection import Connection

OK = httpx.Response(200, json={"data": {}})


def client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(handler))


def stuck(request):
    raise httpx.PoolTimeout("no connection", request=request)


async def test_a_pool_timeout_is_sent_again_on_a_new_pool_with_the_same_auth():
    seen = []

    def fine(request):
        seen.append(request.headers.get("Authorization"))
        return OK

    old = client(stuck)
    old.auth = ("user", "secret")
    connection = Connection(old, renew=lambda: client(fine))
    responses = await asyncio.gather(*(connection.send(old.build_request("GET", "/a")) for _ in range(3)))
    await asyncio.sleep(0)

    assert [r.status_code for r in responses] == [200] * 3 and all(seen)
    assert old.is_closed and not connection.client.is_closed


async def test_without_a_way_to_renew_a_pool_timeout_is_raised():
    only = client(stuck)
    with pytest.raises(httpx.PoolTimeout):
        await Connection(only).send(only.build_request("GET", "/a"))


async def test_a_proxy_that_breaks_tunnels_does_not_wedge_the_pool():
    """httpcore keeps a tunnel whose TLS handshake failed for ever: with room for one, the next request starves."""
    async def answer(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await writer.drain()
        writer.close()  # before the handshake

    async with await asyncio.start_server(answer, "127.0.0.1", 0) as server:
        proxy = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"

        def new() -> httpx.AsyncClient:
            return httpx.AsyncClient(proxy=proxy, trust_env=False, limits=httpx.Limits(max_connections=1),
                                     timeout=httpx.Timeout(5.0, pool=0.1))

        connection = Connection(new(), renew=new)
        for _ in range(3):  # the failure stays what it is: never PoolTimeout
            with pytest.raises(httpx.ConnectError):
                await connection.send(connection.client.build_request("GET", "https://example.test/a"))
        await connection.aclose()
