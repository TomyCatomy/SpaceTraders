"""Trading settings tools."""
from mcp.server.mcpserver import MCPServer

from mcp_server.client import HQClient
from mcp_server.tools.base import READ, WRITE, read, send


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def trading_settings() -> str:
        """`min_stop_profit`: credits a stop must add before a trip with `route_trade` trades there."""
        return await read(hq, "/settings/trading", detail=True)

    @mcp.tool(annotations=WRITE)
    async def set_trading_settings(min_stop_profit: int) -> str:
        """Set `min_stop_profit` (stored across restarts; the startup script moves it to aim at its request use)."""
        return await send(hq, "PUT", "/settings/trading", json={"min_stop_profit": min_stop_profit}, detail=True)
