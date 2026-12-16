"""Operation tools: list, get, kinds, start, stop, pause, resume, patch (title, labels, live params, target)."""
from typing import Any

from mcp.server.mcpserver import MCPServer

from mcp_server import views
from mcp_server.client import HQClient
from mcp_server.compact import DEFAULT_LIMIT
from mcp_server.entries import Entry, plain
from mcp_server.tools.base import READ, STOP, WRITE, read, send


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def operations(status: str | None = None, kind: str | None = None, ship: str | None = None,
                         finished: bool = False, limit: int = DEFAULT_LIMIT, detail: bool = False) -> str:
        """Running operations (starting, running, waiting, paused); `finished` adds history. Filters: `status`,
        `kind`, `ship` (a member)."""
        params = {"status": status, "kind": kind, "ship": ship, "finished": finished or None}
        return await read(hq, "/operations", params=params, detail=detail, limit=limit, shape=views.operations)

    @mcp.tool(annotations=READ)
    async def operation(operation_id: str, detail: bool = False) -> str:
        """One operation: status, members, params, recent history, loans."""
        return await read(hq, f"/operations/{operation_id}", detail=detail, shape=views.operation)

    @mcp.tool(annotations=READ)
    async def operation_kinds(kind: str | None = None) -> str:
        """The kinds you can start: roles (min-max), param names (`*` = changeable while running), limits. With
        `kind`: that kind's full params JSON schema."""
        if kind is None:
            return await read(hq, "/operations/kinds", shape=views.kinds, limit=40)
        return await read(hq, f"/operations/kinds/{kind}", detail=True)

    @mcp.tool(annotations=WRITE)
    async def start_operation(kind: str, ships: dict[str, list[Entry]], params: dict[str, Any] | None = None) -> str:
        """Start an operation. `ships`: role -> entries, each a ship symbol, {"ship", "site", "mode"} or
        {"buy": {"type", "count", "site", "mode", "max_price", "credit_reserve"}}: site and mode go INSIDE `buy`.
        Roles: see operation_kinds. `params` by the kind's schema. Refusals carry a `code` and `fix`."""
        body = {"kind": kind, "ships": plain(ships), "params": params or {}}
        return await send(hq, "POST", "/operations", json=body, shape=views.operation)

    @mcp.tool(annotations=STOP)
    async def stop_operation(operation_id: str, release: bool = False) -> str:
        """Stop an operation; its ships are held (`release`: left idle for automation)."""
        return await send(hq, "DELETE", f"/operations/{operation_id}", params={"release": release or None})

    @mcp.tool(annotations=WRITE)
    async def pause_operation(operation_id: str) -> str:
        """Pause after the step in flight; it keeps its ships."""
        return await send(hq, "POST", f"/operations/{operation_id}/pause")

    @mcp.tool(annotations=WRITE)
    async def resume_operation(operation_id: str) -> str:
        """Undo a pause."""
        return await send(hq, "POST", f"/operations/{operation_id}/resume")

    @mcp.tool(annotations=WRITE)
    async def patch_operation(operation_id: str, title: str | None = None, labels: list[str] | None = None,
                              params: dict[str, Any] | None = None, target: dict[str, Any] | None = None) -> str:
        """Change `title`, `labels`, live `params` (marked * in operation_kinds), or the automation `target`
        ({"ships": 6, "roles": {...}, "buy": {"ship_type", "credit_reserve", "max_price"}}; {} removes it)."""
        body = {k: v for k, v in {"title": title, "labels": labels, "params": params, "target": target}.items()
                if v is not None}
        return await send(hq, "PATCH", f"/operations/{operation_id}", json=body, shape=views.operation)
