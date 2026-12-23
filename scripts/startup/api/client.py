"""`HqClient`: each command as its HQ request. A reply that is lost is never sent again here: the caller records the
attempt, and its next look shows whether the command ran."""
from typing import Any

import httpx

from scripts.startup.api.requests import request_of
from scripts.startup.api.results import ErrorKind, Result

TIMEOUT = 120.0  # seconds of real time


class HqClient:
    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None):
        # trust_env off: HQ is on this machine, never behind a proxy
        self._http = httpx.AsyncClient(base_url=base_url, transport=transport, timeout=TIMEOUT, trust_env=False)

    async def execute(self, command: Any) -> Result:
        method, path, body = request_of(command)
        try:
            response = await self._http.request(method, path, **body)
        except httpx.TransportError as error:
            return Result(ok=False, error=f"no reply from HQ ({type(error).__name__}): checked on the next look",
                          error_kind=ErrorKind.UNAVAILABLE)
        if response.is_success:
            return Result(ok=True)
        data = response.json()
        return Result(ok=False, error=data.get("error"), error_kind=data.get("error_kind"))

    async def rescan(self) -> None:
        """Have the dispatcher scan the ships now. Best effort: it also rescans by itself."""
        try:
            await self._http.post("/automation/rescan")
        except httpx.TransportError:
            pass

    async def close(self) -> None:
        await self._http.aclose()
