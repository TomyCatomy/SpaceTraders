"""The trade log tool."""
from mcp.server.mcpserver import MCPServer

from mcp_server.client import HQClient
from mcp_server.compact import render
from mcp_server.tools.base import READ


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def trades(stage: str | None = None, since: str | None = None, hours: float | None = None,
                     system: str | None = None, operation_id: str | None = None, ship: str | None = None,
                     limit: int = 20) -> str:
        """Trade log. Trading performance = `totals` (completed trades only). Rows: a buy lot and its sales with
        stage (planned, buying, carrying, selling, completed, abandoned), cost, revenue, net; fuel/jumps apart.
        Filters: `stage`, `since` (ISO) / `hours`, `system`, `operation_id`, `ship`; `limit` 0: totals only."""
        params = {"stage": stage, "since": since, "hours": hours, "system": system, "operation_id": operation_id,
                  "ship": ship, "limit": min(max(limit, 0), 5000)}
        return render(await hq.request("GET", "/trades", params=params), limit=0)
