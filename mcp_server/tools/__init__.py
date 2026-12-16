"""The tool groups; each module has `register(mcp, hq)`."""
from mcp_server.tools import automation, fleet, income, markets, members, operations, prospects, status

GROUPS = (status, fleet, operations, members, automation, prospects, income, markets)

__all__ = ["GROUPS"]
