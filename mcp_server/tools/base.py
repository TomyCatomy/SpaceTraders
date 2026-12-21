"""What every tool module shares: the request helpers and the tool annotations."""
from collections.abc import Callable
from typing import Any

from mcp.types import ToolAnnotations

from mcp_server import views
from mcp_server.client import HQClient
from mcp_server.compact import DEFAULT_LIMIT, render

READ = ToolAnnotations(readOnlyHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False)
STOP = ToolAnnotations(readOnlyHint=False, destructiveHint=True)


async def read(hq: HQClient, path: str, *, params: dict[str, Any] | None = None, detail: bool = False,
               limit: int = DEFAULT_LIMIT, shape: Callable[[Any], Any] | None = None) -> str:
    """GET `path`, shaped and trimmed (or HQ's full JSON with `detail`)."""
    return render(await hq.request("GET", path, params=params), detail=detail, limit=limit, shape=shape)


async def send(hq: HQClient, method: str, path: str, *, json: Any = None, params: dict[str, Any] | None = None,
               shape: Callable[[Any], Any] | None = None, detail: bool = False,
               changed: dict[str, Any] | None = None) -> str:
    """A command (a refusal has raised a tool error by now). HQ's command result becomes a short confirmation: ok,
    operation id, ships affected, `changed` (what was asked); `detail`: HQ's full answer, state included."""
    answer = await hq.request(method, path, params=params, json=json)
    if shape is None and not detail and views.is_command_result(answer):
        return render(views.confirmation(answer, changed), limit=50)
    return render(answer, detail=detail, limit=50, shape=shape)
