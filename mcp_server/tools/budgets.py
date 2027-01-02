"""Budget tools: the budgets beside the default one, and cancelling a funding request."""
from typing import Any
from urllib.parse import quote

from mcp.server.mcpserver import MCPServer

from mcp_server.client import HQClient
from mcp_server.tools.base import READ, STOP, WRITE, read, send


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def budgets(detail: bool = False) -> str:
        """The budgets beside the default one: target, routing rules, ranks, `held` (goods counted), `refill_seconds`
        with the `balance` left of this period, and one-time cash (`drop`) not yet spent."""
        return await read(hq, "/budget/budgets", detail=detail)

    @mcp.tool(annotations=WRITE)
    async def set_budget(name: str, target: int, routes: list[dict[str, Any]] | None = None, priority: int = 1,
                         funding: int = 1, refill_seconds: float = 0) -> str:
        """Create or replace a budget of `target` credits (stored across restarts). Without `routes` nothing may spend
        it: money held back. A route: {kind: CONTRACT|SHIP|GATE|TRADE|FEED|JUMP, key_prefix?, boost?, main_first?,
        jumps?, compounds?}. Higher `priority` wins a request fitting several; higher `funding` is filled first.
        `refill_seconds`: `target` is what may be spent per period (0: refilled at once)."""
        body = {"target": target, "routes": routes or [], "priority": priority, "funding": funding,
                "refill_seconds": refill_seconds}
        return await send(hq, "PUT", f"/budget/budgets/{quote(name, safe='')}", json=body, detail=True)

    @mcp.tool(annotations=WRITE)
    async def drop_cash(name: str, amount: int, drop_id: str) -> str:
        """Give budget `name` `amount` once, on top of its target; it stays until spent. The same `drop_id` as the
        latest drop adds nothing."""
        body = {"amount": amount, "id": drop_id}
        return await send(hq, "POST", f"/budget/budgets/{quote(name, safe='')}/drops", json=body, detail=True)

    @mcp.tool(annotations=STOP)
    async def delete_budget(name: str) -> str:
        """Remove a budget: its money is the default budget's again."""
        return await send(hq, "DELETE", f"/budget/budgets/{quote(name, safe='')}", detail=True)

    @mcp.tool(annotations=STOP)
    async def cancel_funding(key: str) -> str:
        """Cancel funding request `key` (as `budget` lists it): its money is freed and it gets none until a restart."""
        return await send(hq, "DELETE", f"/budget/claims/{quote(key, safe=':')}", detail=True)
