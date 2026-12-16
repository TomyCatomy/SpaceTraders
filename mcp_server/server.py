"""`create_server`: the MCP server over an `HQClient`."""
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from mcp_server import resources
from mcp_server.arguments import render_problems
from mcp_server.client import HQClient
from mcp_server.tools import GROUPS

INSTRUCTIONS = (
    "Operate the SpaceTraders fleet through HQ. Start with `overview`; `attention` items carry `fix` requests: "
    "do them with the matching tool. A tool error is HQ's error body (`code`, `fix`, `blocked_by`). "
    "Lists are cut to `limit` rows; `detail=true` returns HQ's full JSON. Arguments: `ship` is a ship symbol, "
    "`operation_id` an operation's id, `rule_id` a rule's."
)


class HQServer(MCPServer):
    """An MCPServer whose wrong-argument errors are one short line, not pydantic's dump."""

    def tool(self, *args: Any, **kwargs: Any):
        """Tools answer with one JSON text (no `structuredContent` wrapper holding the same JSON as a string)."""
        return super().tool(*args, **{"structured_output": False, **kwargs})

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None):
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            if not isinstance(exc.__cause__, ValidationError):
                raise
            tool = self._tool_manager.get_tool(name)
            takes = list((tool.parameters if tool else {}).get("properties", {}))
            raise ToolError(render_problems(exc.__cause__, arguments, takes, name)) from exc


def create_server(hq: HQClient) -> MCPServer:
    mcp = HQServer("spacetraders-hq", instructions=INSTRUCTIONS)
    for group in GROUPS:
        group.register(mcp, hq)
    resources.register(mcp, hq)
    return mcp
