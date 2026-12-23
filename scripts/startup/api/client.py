"""`HqClient`: what the script reads (`reads.py`, `history.py`) and each command as its HQ request.
A command whose reply is lost is never sent again here: the caller records the attempt, and its next look shows whether
it ran."""
from typing import Any

import httpx

from scripts.startup.api.history import HistoryReads
from scripts.startup.api.requests import request_of
from scripts.startup.api.results import ErrorKind, Result


class HqClient(HistoryReads):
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
