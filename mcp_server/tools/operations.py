"""Operation tools: list, get, kinds, start, stop, pause, resume, patch (title, labels, live params, target)."""
from typing import Any

from mcp.server.mcpserver import MCPServer

from mcp_server import views
from mcp_server.client import HQClient
from mcp_server.compact import DEFAULT_LIMIT, dump, shrink
from mcp_server.entries import Entry
from mcp_server.shapes import start_ships
from mcp_server.tools.base import READ, STOP, WRITE, read, send


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def operations(status: str | None = None, kind: str | None = None, ship: str | None = None,
                         finished: bool = False, limit: int = DEFAULT_LIMIT, offset: int = 0,
                         detail: bool = False) -> str:
        """Running operations (starting, running, waiting, paused); `finished` adds history. Filters: `status`,
        `kind` (also an actor kind such as contract_plan), `ship` (a member). A cut list ends with a marker
        saying how many more there are: page with `offset`."""
        params = {"status": status, "kind": kind, "ship": ship, "finished": finished or None}
        rows = await hq.request("GET", "/operations", params=params)
        page = rows[offset:offset + limit] if limit > 0 else rows[offset:]
        more = len(rows) - offset - len(page)
        note = [f"+{more} more: offset={offset + len(page)}, limit={limit}"] if more > 0 else []
        return dump([*(page if detail else shrink(views.operations(page), 0)), *note])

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
    async def start_operation(kind: str, ships: dict[str, list[Entry]] | list[Entry],
                              params: dict[str, Any] | None = None, title: str | None = None,
                              labels: list[str] | None = None, take: bool = False, role: str | None = None,
                              site: str | None = None) -> str:
        """Start an operation. `ships`: ROLE -> entries (a symbol, {"ship","site","mode"} or {"buy": {"type","count",
        "site","mode","max_price","credit_reserve"}}: site/mode INSIDE buy), e.g. kind="extraction", ships={"extractor":
        [{"ship":"M1","site":"X1-A-B"}],"transport":["T1"]}; or a list with `role` (`site`). Roles: operation_kinds.
        `take`: ships in a pool leave it first. Refusals have `code` and `fix`."""
        body = {"kind": kind, "ships": start_ships(ships, role, site), "params": params or {}, "title": title,
                "labels": labels, "take": take or None}
        return await send(hq, "POST", "/operations", json={k: v for k, v in body.items() if v is not None},
                          shape=views.operation)

    @mcp.tool(annotations=STOP)
    async def stop_operation(operation_id: str, release: bool = False, detail: bool = False) -> str:
        """Stop an operation; its ships are held (`release`: left idle for automation)."""
        return await send(hq, "DELETE", f"/operations/{operation_id}", params={"release": release or None},
                          detail=detail, changed={"release": release})

    @mcp.tool(annotations=WRITE)
    async def pause_operation(operation_id: str, detail: bool = False) -> str:
        """Pause after the step in flight; it keeps its ships."""
        return await send(hq, "POST", f"/operations/{operation_id}/pause", detail=detail)

    @mcp.tool(annotations=WRITE)
    async def resume_operation(operation_id: str, detail: bool = False) -> str:
        """Undo a pause."""
        return await send(hq, "POST", f"/operations/{operation_id}/resume", detail=detail)

    @mcp.tool(annotations=WRITE)
    async def patch_operation(operation_id: str, title: str | None = None, labels: list[str] | None = None,
                              params: dict[str, Any] | None = None, target: dict[str, Any] | None = None) -> str:
        """Change `title`, `labels` (replace them; both shown by operation / operations), live `params` (marked *
        in operation_kinds), or the automation `target`
        ({"ships": 6, "roles": {...}, "buy": {"ship_type", "credit_reserve", "max_price"}}; {} removes it)."""
        body = {k: v for k, v in {"title": title, "labels": labels, "params": params, "target": target}.items()
                if v is not None}
        return await send(hq, "PATCH", f"/operations/{operation_id}", json=body, shape=views.operation)
