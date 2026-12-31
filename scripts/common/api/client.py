"""`HqClient`: what the script reads (`reads.py`, `history.py`, `computed_reads.py`) and each command as its HQ request.
A command whose reply is lost is never sent again here: the caller records the attempt, and its next look shows whether
it ran."""
from typing import Any, Self

import httpx

from scripts.common.api.computed_reads import HqComputedReads
from scripts.common.api.events import HqEvents
from scripts.common.api.reads import HqUnavailable
from scripts.common.api.requests import request_of
from scripts.common.api.results import ErrorKind, Result
from scripts.common.api.views import BudgetState


def _actor_id(response: httpx.Response) -> str | None:
    try:
        data = response.json()
    except ValueError:
        return None
    return data.get("actor_id") if isinstance(data, dict) else None


class HqClient(HqComputedReads):
    @classmethod
    def sharing(cls, other: "HqClient") -> Self:
        """A client of this kind on `other`'s connection (which `other` closes)."""
        shared = cls.__new__(cls)
        shared._http = other._http
        return shared

    def events(self, types: list[str]) -> HqEvents:
        return HqEvents(self._http, types)

    async def execute(self, command: Any) -> Result:
        method, path, body = request_of(command)
        try:
            response = await self._http.request(method, path, **body)
        except httpx.TransportError as error:
            return Result(ok=False, error=f"no reply from HQ ({type(error).__name__}): checked on the next look",
                          error_kind=ErrorKind.UNAVAILABLE)
        if response.is_success:
            return Result(ok=True, actor_id=_actor_id(response))
        try:
            data = response.json()
        except ValueError:  # a crashed request answers plain text
            return Result(ok=False, error=f"HQ answered {response.status_code}: {response.text[:200]}",
                          error_kind=ErrorKind.UNAVAILABLE)
        return Result(ok=False, error=data.get("error"), error_kind=data.get("error_kind"))

    async def rescan(self) -> None:
        """Wake the dispatcher to scan now (its cached fleet list will do). Best effort: it also rescans by itself."""
        try:
            await self._http.post("/automation/rescan", params={"fresh": "false"})
        except httpx.TransportError:
            pass

    async def set_budget(self, name: str, body: dict[str, Any]) -> None:
        """Create or replace budget `name` (PUT: safe to send again, so it is, every look)."""
        await self._write("PUT", f"/budget/budgets/{name}", json=body)

    async def budgets(self) -> list[BudgetState]:
        return await self._get("/budget/budgets", list[BudgetState])

    async def drop_cash(self, name: str, amount: int, drop_id: str) -> None:
        """One-time cash for budget `name` (the same `drop_id` again adds nothing, so it may be sent again)."""
        await self._write("POST", f"/budget/budgets/{name}/drops", json={"amount": amount, "id": drop_id})

    async def remove_budget(self, name: str) -> None:
        """Remove budget `name`, if there is one."""
        await self._write("DELETE", f"/budget/budgets/{name}", missing=404)

    async def _write(self, method: str, path: str, missing: int | None = None, **body: Any) -> None:
        try:
            response = await self._http.request(method, path, **body)
        except httpx.TransportError as error:
            raise HqUnavailable(f"{method} {path}: {type(error).__name__}") from error
        if not response.is_success and response.status_code != missing:
            raise HqUnavailable(f"{method} {path}: {response.status_code} {response.text[:200]}")

    async def close(self) -> None:
        await self._http.aclose()
