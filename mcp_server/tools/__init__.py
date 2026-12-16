"""The tool groups; each module has `register(mcp, hq)`."""
from mcp_server.tools import automation, fleet, income, members, operations, prospects, status

GROUPS = (status, fleet, operations, members, automation, prospects, income)

__all__ = ["GROUPS"]
