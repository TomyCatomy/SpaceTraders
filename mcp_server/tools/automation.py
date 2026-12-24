"""Automation tools: the switch and the rules (list, add, update, delete, order, preview)."""
from typing import Any

from mcp.server.mcpserver import MCPServer

from mcp_server.client import HQClient
from mcp_server.tools.base import READ, STOP, WRITE, read, send


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def automation() -> str:
        """Automation settings: `enabled`, `rescan_seconds`, `fleet_max_age_seconds`, number of rules."""
        return await read(hq, "/automation")

    @mcp.tool(annotations=WRITE)
    async def set_automation(enabled: bool | None = None, rescan_seconds: float | None = None,
                             fleet_max_age_seconds: float | None = None) -> str:
        """Switch automation on/off (running operations go on), or change the rescan interval or how old a cached
        fleet list a scan may reuse (seconds; 0: always read the API)."""
        given = {"enabled": enabled, "rescan_seconds": rescan_seconds, "fleet_max_age_seconds": fleet_max_age_seconds}
        body = {k: v for k, v in given.items() if v is not None}
        return await send(hq, "PATCH", "/automation", json=body)

    @mcp.tool(annotations=READ)
    async def rules(detail: bool = False) -> str:
        """The rules in the order they are tried, with how many operations each started."""
        return await read(hq, "/automation/rules", detail=detail)

    @mcp.tool(annotations=WRITE)
    async def add_rule(rule: dict[str, Any], position: int | None = None) -> str:
        """Add a rule: {"name", "match": {...}, "do": {"join"|"start"|"hold": ...}, "limits": {...}}; `position`
        defaults to last."""
        return await send(hq, "POST", "/automation/rules", json={**rule, "position": position})

    @mcp.tool(annotations=WRITE)
    async def update_rule(rule_id: str, changes: dict[str, Any]) -> str:
        """Replace fields of a rule: name, enabled, match, do, limits (each as a whole)."""
        return await send(hq, "PATCH", f"/automation/rules/{rule_id}", json=changes)

    @mcp.tool(annotations=STOP)
    async def delete_rule(rule_id: str) -> str:
        """Remove a rule; the operations it started go on."""
        return await send(hq, "DELETE", f"/automation/rules/{rule_id}")

    @mcp.tool(annotations=WRITE)
    async def order_rules(rule_ids: list[str]) -> str:
        """Put the rules in this order (every id once)."""
        return await send(hq, "POST", "/automation/rules/order", json={"ids": rule_ids})

    @mcp.tool(annotations=READ)
    async def preview_rules(rule_id: str | None = None, rule: dict[str, Any] | None = None,
                            position: int | None = None) -> str:
        """Dry run, nothing is started: a stored rule (`rule_id`), a draft `rule` at `position`, or with neither what
        all rules would do with every idle ship."""
        if rule_id is not None:
            return await send(hq, "POST", f"/automation/rules/{rule_id}/preview")
        body = {"rule": rule, "position": position} if rule is not None else None
        return await send(hq, "POST", "/automation/rules/preview", json=body)
