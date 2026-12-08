"""The live smoke test's helpers: the .env reader, the request recorder and a call that prints its outcome."""
import math
import time
from email.utils import parsedate_to_datetime

import httpx


def load_env(path: str = ".env") -> dict[str, str]:
    with open(path) as f:
        lines = [line.strip() for line in f]
    pairs = [line.split("=", 1) for line in lines if line and not line.startswith("#") and "=" in line]
    return {key.strip(): value.strip() for key, value in pairs}


class Recorder:
    """httpx event hooks: counts requests and bounds the server clock offset from `Date` headers."""

    def __init__(self):
        self.count = 0
        self.log: list[str] = []
        self._sent: dict[int, float] = {}
        self.lo = -math.inf  # server - local, lower bound (seconds)
        self.hi = math.inf

    async def on_request(self, request: httpx.Request):
        self._sent[id(request)] = time.time()

    async def on_response(self, response: httpx.Response):
        received = time.time()
        sent = self._sent.pop(id(response.request), received)
        self.count += 1
        self.log.append(f"{response.status_code} {response.request.method} {response.request.url.path}")
        date = response.headers.get("date")
        if date:
            server = parsedate_to_datetime(date).timestamp()  # truncated to the second: true time in [d, d+1)
            self.lo = max(self.lo, server - received)
            self.hi = min(self.hi, server + 1 - sent)


async def measure(label: str, coro):
    try:
        result = await coro
        print(f"{label}: 2xx -> {result.model_dump(mode='json')}")
    except httpx.HTTPStatusError as error:
        print(f"{label}: {error.response.status_code} -> {error.response.text}")
