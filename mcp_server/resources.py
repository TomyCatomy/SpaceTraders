"""Resources: the operation kinds and the overview, for clients that pin them into context."""
from mcp.server.mcpserver import MCPServer

from mcp_server import views
from mcp_server.client import HQClient
from mcp_server.tools.base import read


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.resource("hq://operation-kinds", mime_type="application/json")
    async def operation_kinds() -> str:
        """The operation kinds: roles, param names (`*` = live), limits."""
        return await read(hq, "/operations/kinds", shape=views.kinds, limit=40)

    @mcp.resource("hq://overview", mime_type="application/json")
    async def overview() -> str:
        """Credits, ships by state, operations, attention items."""
        return await read(hq, "/overview", shape=views.overview)
