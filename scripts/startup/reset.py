"""When the game server resets next (its public status page; no agent needed): ships must pay back before it."""
import logging
from datetime import datetime

import httpx

log = logging.getLogger("startup")


async def next_reset(base_url: str, transport: httpx.AsyncBaseTransport | None = None) -> datetime | None:
    """`serverResets.next` of `GET /`, or None when the server does not say."""
    try:
        async with httpx.AsyncClient(base_url=base_url, transport=transport, timeout=10) as http:
            status = (await http.get("/")).raise_for_status().json()
        return datetime.fromisoformat(status["serverResets"]["next"])
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as error:
        log.warning("the next server reset is unknown: %s", type(error).__name__)
        return None
