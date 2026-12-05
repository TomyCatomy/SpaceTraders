import asyncio

import httpx
import pytest

from client.httpx_wrapping.rate_limit_transport import RateLimitTransport


async def test_requests_are_spaced_by_the_interval():
    loop = asyncio.get_running_loop()
    starts = []

    def handler(request):
        starts.append(loop.time())
        return httpx.Response(200)

    transport = RateLimitTransport(httpx.MockTransport(handler), max_per_second=20)
    async with httpx.AsyncClient(transport=transport, base_url="https://example.test") as http:
        await asyncio.gather(*(http.get("/") for _ in range(4)))

    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert len(starts) == 4
    assert all(gap >= 0.05 - 0.01 for gap in gaps)


def test_rejects_non_positive_rate():
    with pytest.raises(ValueError):
        RateLimitTransport(httpx.MockTransport(lambda r: httpx.Response(200)), max_per_second=0)
