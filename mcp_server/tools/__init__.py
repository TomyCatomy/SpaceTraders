"""The tool groups; each module has `register(mcp, hq)`."""
from mcp_server.tools import (
    automation,
    budgets,
    construction,
    fleet,
    income,
    markets,
    members,
    operations,
    prospects,
    status,
    supply_chain,
    trades,
    trading,
)

GROUPS = (status, budgets, fleet, operations, members, automation, prospects, income, markets, supply_chain,
          construction, trading,
          trades)

__all__ = ["GROUPS"]
