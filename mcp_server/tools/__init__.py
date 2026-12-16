"""The tool groups; each module has `register(mcp, hq)`."""
from mcp_server.tools import automation, construction, fleet, income, markets, members, operations, prospects, status

GROUPS = (status, fleet, operations, members, automation, prospects, income, markets, construction)

__all__ = ["GROUPS"]
