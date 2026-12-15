"""`create_server`: the MCP server over an `HQClient`."""
from mcp.server.mcpserver import MCPServer

from mcp_server import resources
from mcp_server.client import HQClient
from mcp_server.tools import GROUPS

INSTRUCTIONS = (
    "Operate the SpaceTraders fleet through HQ. Start with `overview`; `attention` items carry `fix` requests: "
    "do them with the matching tool. A tool error is HQ's error body (`code`, `fix`, `blocked_by`). "
    "Lists are cut to `limit` rows; `detail=true` returns HQ's full JSON."
)


def create_server(hq: HQClient) -> MCPServer:
    mcp = MCPServer("spacetraders-hq", instructions=INSTRUCTIONS)
    for group in GROUPS:
        group.register(mcp, hq)
    resources.register(mcp, hq)
    return mcp
