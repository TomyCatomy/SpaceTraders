"""Prospect tools: ranked opportunities (trade, extraction, ship prices)."""
from typing import Literal

from mcp.server.mcpserver import MCPServer

from mcp_server import views
from mcp_server.client import HQClient
from mcp_server.tools.base import READ, read


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def prospects(kind: Literal["all", "trade", "extraction", "ships"] = "all", system: str | None = None,
                        ship: str | None = None, rank: Literal["cycle", "first_cycle"] = "cycle", limit: int = 10,
                        detail: bool = False) -> str:
        """Ranked opportunities from real cached prices: trade routes and extraction sites by credits per hour,
        ship types with price outliers. `ship` adds that ship's trip to each trade route; `rank=first_cycle`
        orders by it."""
        path = "/prospects" if kind == "all" else f"/prospects/{kind}"
        params = {"system": system, "limit": limit, "ship": ship, "rank": rank if kind in ("all", "trade") else None}
        return await read(hq, path, params=params, detail=detail, limit=limit, shape=views.prospects)
