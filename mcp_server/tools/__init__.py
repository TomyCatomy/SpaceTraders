"""The tool groups; each module has `register(mcp, hq)`."""
from mcp_server.tools import automation, fleet, members, operations, prospects, status

GROUPS = (status, fleet, operations, members, automation, prospects)

__all__ = ["GROUPS"]
