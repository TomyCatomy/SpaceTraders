"""Prospect tools: ranked opportunities (trade, extraction, ship prices) and the extraction sites' reach."""
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from mcp_server import views
from mcp_server.client import HQClient
from mcp_server.compact import render
from mcp_server.tools.base import READ, read

MAX_REACH_SYSTEMS = 3


async def _reach(hq: HQClient, sites: list[dict[str, Any]], system: str | None, ship: str, drift: bool) -> dict:
    """waypoint -> how `ship` gets to that site, from the extraction-sites view of the sites' systems."""
    systems = [system] if system else list(dict.fromkeys(s["system"] for s in sites))[:MAX_REACH_SYSTEMS]
    found: dict[str, Any] = {}
    for name in systems:
        for mode in ("MINE", "SIPHON"):
            params = {"ships": ship, "drift": ship if drift else None, "mode": mode}
            for row in await hq.request("GET", f"/systems/{name}/extraction-sites", params=params):
                found[row["waypoint"]] = {"reachable": row.get("reachable"), "trip_seconds": row.get("trip_seconds"),
                                          **(views.reach(row["access"][0]) if row.get("access") else {})}
    return found


async def _extraction(hq: HQClient, params: dict[str, Any], ship: str, drift: bool, limit: int, detail: bool) -> str:
    data = await hq.request("GET", "/prospects/extraction", params=params)
    system = params.get("system") or await _ship_system(hq, ship)
    reach = await _reach(hq, data.get("sites", []), system, ship, drift)
    sites = [{**site, "reach": reach.get(site["waypoint"])} for site in data.get("sites", [])]
    return render({**data, "sites": sites}, detail=detail, limit=limit, shape=views.prospects)


async def _ship_system(hq: HQClient, ship: str) -> str | None:
    """The system the ship is in: reach is computed there (the ranking has sites of every system)."""
    return ((await hq.request("GET", f"/fleet/ships/{ship}")).get("location") or {}).get("system")


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def prospects(kind: Literal["all", "trade", "extraction", "ships"] = "all", system: str | None = None,
                        ship: str | None = None, drift: bool = False, rank: Literal["cycle", "first_cycle"] = "cycle",
                        limit: int = 10, detail: bool = False) -> str:
        """Ranked opportunities from real cached prices: trade routes and extraction sites by credits per hour,
        ship types with price outliers. `ship` adds that ship's trip to each trade route (`rank=first_cycle` orders
        by it) and, for kind extraction, its `reach` per site (how, seconds; `drift`: a ship that may drift there)."""
        path = "/prospects" if kind == "all" else f"/prospects/{kind}"
        params = {"system": system, "limit": limit, "ship": ship, "rank": rank if kind in ("all", "trade") else None}
        if kind == "extraction" and ship:
            return await _extraction(hq, {"system": system, "limit": limit}, ship, drift, limit, detail)
        return await read(hq, path, params=params, detail=detail, limit=limit, shape=views.prospects)

    @mcp.tool(annotations=READ)
    async def extraction_sites(system: str, ships: list[str] | None = None, drift: list[str] | None = None,
                               mode: Literal["MINE", "SIPHON"] = "MINE", limit: int = 15,
                               offset: int = 0, type: str | None = None, has_surveys: bool | None = None,
                               detail: bool = False) -> str:
        """Asteroids (MINE) or gas giants (SIPHON) of `system` ranked by credits per hour per extractor, with the
        surveys, markets and, for each of `ships`, how it reaches the site (CRUISE, CARGO_FUEL, DRIFT, null = out of
        reach; `drift`: ships that may drift one way). A cut list says "+N more": page with `offset`; narrow it with
        `type` (e.g. ENGINEERED_ASTEROID) and `has_surveys` (true: only surveyed, false: only unsurveyed)."""
        params = {"mode": mode, "ships": ships, "drift": drift, "type": type, "has_surveys": has_surveys,
                  "offset": offset or None}
        return await read(hq, f"/systems/{system}/extraction-sites", params=params, detail=detail, limit=limit,
                          shape=lambda rows: [views.extraction_site(r) for r in rows])
