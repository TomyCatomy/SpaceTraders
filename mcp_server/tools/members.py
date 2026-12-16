"""Operation ships and sites: add, remove, move members; extraction sites' sale mode."""
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from mcp_server import views
from mcp_server.client import HQClient
from mcp_server.entries import Buy, Entry, Mode, plain
from mcp_server.shapes import add_bodies, site_of
from mcp_server.tools.base import READ, STOP, WRITE, read, send

Sale = Literal["transport", "here", "auto", "best"]


def _body(**fields: Any) -> dict[str, Any]:
    return {k: v for k, v in fields.items() if v is not None and v is not False and v != []}


def _symbols(ships: Any) -> list[str] | None:
    """The ship symbols of a `ships` argument in either shape (for a move)."""
    flat = [e for v in ships.values() for e in v] if isinstance(ships, dict) else ships
    return None if flat is None else [e if isinstance(e, str) else getattr(e, 'ship', None) for e in flat]


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def operation_ships(operation_id: str, detail: bool = False) -> str:
        """The members of an operation with role, site, state and place; a lent ship has `lent_from` (its lender,
        release it here) or `lent_to` (its borrower, release it there)."""
        return await read(hq, f"/operations/{operation_id}/ships", detail=detail, shape=views.members)

    @mcp.tool(annotations=WRITE)
    async def add_ships(operation_id: str, ships: list[Entry] | dict[str, list[Entry]] | None = None,
                        buy: list[Buy] | None = None, role: str | None = None, site: str | None = None,
                        mode: Mode | None = None, sale: Sale | None = None, drift: bool | None = None,
                        from_operation_id: str | None = None, to_role: str | None = None,
                        detail: bool = False) -> str:
        """Add ships (or `buy` entries) to an operation: `ships` a list of symbols (with `role`, `site`) or ROLE ->
        entries as in start_operation. `role` defaults to the only live one; extraction roles need `site` (see
        operation_sites; `mode` for a new one), also `sale`, `drift`. `from_operation_id`: move them from there.
        Short confirmation; `detail`: full state."""
        if from_operation_id is not None:
            return await move_ships(from_operation_id, ships=_symbols(ships), to_operation_id=operation_id,
                                    to_role=to_role or role, site=site, mode=mode, sale=sale, drift=drift,
                                    detail=detail)
        out = []
        for body in add_bodies(ships, role, site, mode):
            body = {**body, **_body(buy=plain(buy) if "buy" not in body else None, sale=sale, drift=drift)}
            out.append(await send(hq, "POST", f"/operations/{operation_id}/ships", json=body, detail=detail,
                                  changed=body))
        return out[0] if len(out) == 1 else "[" + ",".join(out) + "]"  # one answer per role and site

    @mcp.tool(annotations=STOP)
    async def remove_ships(operation_id: str, ships: list[str] | None = None, count: int | None = None,
                           role: str | None = None, finish_task: bool = False, release: bool = False,
                           detail: bool = False) -> str:
        """Take ships out of an operation: exactly one of `ships` / `count` (own first, then lent ones, which go
        back to their lender whatever `release` says). Held (`release`: idle); `finish_task`: a copy finishes first.
        Short confirmation; `detail`: HQ's full state."""
        body = _body(ships=ships, count=count, role=role, finish_task=finish_task, release=release)
        return await send(hq, "POST", f"/operations/{operation_id}/ships/remove", json=body,
                          detail=detail, changed=body)

    @mcp.tool(annotations=WRITE)
    async def move_ships(operation_id: str, ships: list[str] | None = None, count: int | None = None,
                         to_operation_id: str | None = None, role: str | None = None, to_role: str | None = None,
                         site: str | None = None, mode: Mode | None = None, sale: Sale | None = None,
                         drift: bool | None = None, finish_task: bool = False,
                         detail: bool = False) -> str:
        """Move ships (exactly one of `ships` / `count`) to operation `to_operation_id`, or to another `site` of
        this one. Short confirmation; `detail`: HQ's full state."""
        body = _body(ships=ships, count=count, to=to_operation_id, role=role, to_role=to_role, site=site,
                     mode=mode, sale=sale, drift=drift, finish_task=finish_task)
        return await send(hq, "POST", f"/operations/{operation_id}/ships/move", json=body,
                          detail=detail, changed=body)

    @mcp.tool(annotations=READ)
    async def operation_sites(operation_id: str) -> str:
        """The sites of an extraction operation: ships by role, sale mode, `keep` and the store's `held` stock,
        measured rates, `yields` (source: surveys, assumed gases, or `ledger` = goods its ships actually sold)."""
        return await read(hq, f"/operations/{operation_id}/sites")

    @mcp.tool(annotations=WRITE)
    async def set_site_sale(operation_id: str, waypoint: str | None = None, sale: Sale | None = None,
                            goods: dict[str, str | None] | None = None, backup: dict[str, str | None] | None = None,
                            keep: list[str] | None = None, jettison: list[str] | None = None,
                            prefer_goods: list[str] | None = None, site: str | None = None,
                            detail: bool = False) -> str:
        """Change a site live, only what is given: `sale` (default seller: transport, here, auto, best), `goods`
        ({GOOD: transport|here|best|auto|keep|jettison, null clears}; only the site's `available` modes, else the
        error's `fix` lists them), `keep` / `jettison` (goods with that mode; [] clears), `backup` (kept good ->
        transport|here|best|jettison when no room to keep it), `prefer_goods` (surveyor). `waypoint` (alias `site`)."""
        waypoint = site_of(waypoint, site)
        given = {"sale": sale, "goods": goods, "backup": backup, "keep": keep, "jettison": jettison,
                 "prefer_goods": prefer_goods}
        body = {k: v for k, v in given.items() if v is not None}
        return await send(hq, "PATCH", f"/operations/{operation_id}/sites/{waypoint}", json=body,
                          detail=detail, changed={"waypoint": waypoint, **body})

    @mcp.tool(annotations=STOP)
    async def remove_site(operation_id: str, waypoint: str, release: bool = False, detail: bool = False) -> str:
        """Wind a site down; its ships are held (`release`: idle)."""
        path = f"/operations/{operation_id}/sites/{waypoint}"
        return await send(hq, "DELETE", path, params={"release": release or None}, detail=detail,
                          changed={"waypoint": waypoint, "release": release})
