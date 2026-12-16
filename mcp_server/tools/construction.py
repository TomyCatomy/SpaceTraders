"""Construction progress: what a site (our jump gate) still needs."""
from mcp.server.mcpserver import MCPServer

from mcp_server.client import HQClient
from mcp_server.tools.base import READ, read


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def construction(waypoint: str, detail: bool = False) -> str:
        """Construction progress of a site (the gate under construction) from the cache: per good `required`,
        `fulfilled`, `remaining`, `is_complete`, `fetched_at` (when seen). Why a gate operation waits is its
        `waiting` reason in operation / operations."""
        system = waypoint.rsplit("-", 1)[0]
        return await read(hq, f"/systems/{system}/waypoints/{waypoint}/construction", detail=detail)
