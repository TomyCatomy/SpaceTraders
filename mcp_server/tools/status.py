"""Status tools: overview, budget, stalled actors."""
from mcp.server.mcpserver import MCPServer

from mcp_server import views
from mcp_server.client import HQClient
from mcp_server.tools.base import READ, read


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def overview(detail: bool = False) -> str:
        """Start here: credits, net per hour, ships by state, running operations, and `attention` items, each with
        a ready-made `fix` request (map it to the matching tool)."""
        return await read(hq, "/overview", detail=detail, shape=views.overview)

    @mcp.tool(annotations=READ)
    async def budget(detail: bool = False) -> str:
        """Credits, what claims reserve, free credits, and the claims in rank order (`waiting`: why one holds less
        than it asked)."""
        return await read(hq, "/budget", detail=detail)

    @mcp.tool(annotations=READ)
    async def stalled(minutes: float | None = None) -> str:
        """Running actors whose steps make no progress for `minutes` (default 20), and ships no actor holds."""
        return await read(hq, "/actors/stalled", params={"minutes": minutes})
