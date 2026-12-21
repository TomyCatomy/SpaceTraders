"""HTTP to HQ: one request per tool call, and HQ's error bodies passed through as tool errors."""
import os
from typing import Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from mcp_server.compact import drop_empty, dump

DEFAULT_URL = "http://127.0.0.1:8000"


class HQClient:
    """`http` is an `httpx.AsyncClient` with HQ's base URL (tests give one over ASGI)."""

    def __init__(self, http: httpx.AsyncClient):
        self.http = http

    @classmethod
    def from_env(cls) -> "HQClient":
        return cls(httpx.AsyncClient(base_url=os.environ.get("HQ_URL", DEFAULT_URL), timeout=60))

    async def request(self, method: str, path: str, *, params: dict[str, Any] | None = None,
                      json: Any = None) -> Any:
        """The answer's JSON; a refusal or an unreachable HQ raises `ToolError` with the error body as text."""
        params = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            response = await self.http.request(method, path, params=params, json=json)
        except httpx.HTTPError as exc:
            raise ToolError(dump({"ok": False, "code": "hq_unreachable",
                                  "error": f"cannot reach HQ at {self.http.base_url}: {exc!r}"})) from exc
        if response.status_code >= 400:
            raise ToolError(dump(_error_body(response)))
        return response.json() if response.content else {}


def _error_body(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return {"ok": False, "code": f"http_{response.status_code}", "error": response.text[:500]}
    body = {k: v for k, v in body.items() if k != "detail" or "error" not in body}  # FastAPI's long 422 list
    return {"http": response.status_code, **drop_empty(body)}
