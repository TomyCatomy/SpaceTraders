"""The next server reset, from the game's status page."""
from datetime import UTC, datetime

import httpx

from scripts.common.earning.reset import next_reset


async def test_the_next_reset_is_read_and_its_absence_is_no_error():
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"serverResets": {"next": "2026-12-29T13:00:00.000Z"}})

    assert await next_reset("http://game/v2", httpx.MockTransport(answer)) == datetime(2026, 12, 29, 13, tzinfo=UTC)
    assert await next_reset("http://game/v2", httpx.MockTransport(lambda _: httpx.Response(404))) is None
