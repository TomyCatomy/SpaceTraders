"""When the game server resets next (its public status page; no agent needed): ships must pay back before it."""
import logging
from datetime import datetime

import httpx

log = logging.getLogger("scripts")


GAME_URL = "https://api.spacetraders.io/v2"


def hours_left(reset_at: datetime | None, now: datetime) -> float:
    """Hours until the server reset (infinite while it is not known): a ship must pay back within them."""
    if reset_at is None:
        return float("inf")
    return max(0.0, (reset_at - now).total_seconds() / 3600)


async def next_reset(base_url: str, transport: httpx.AsyncBaseTransport | None = None) -> datetime | None:
    """`serverResets.next` of `GET /`, or None when the server does not say."""
    try:
        async with httpx.AsyncClient(base_url=base_url, transport=transport, timeout=10) as http:
            status = (await http.get("/")).raise_for_status().json()
        return datetime.fromisoformat(status["serverResets"]["next"])
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as error:
        log.warning("the next server reset is unknown: %s", type(error).__name__)
        return None
