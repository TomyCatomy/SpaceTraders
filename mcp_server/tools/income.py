"""Income tools: earnings, the grouped ledger, price history, API usage."""
from typing import Any

from mcp.server.mcpserver import MCPServer

from mcp_server.client import HQClient
from mcp_server.compact import DEFAULT_LIMIT, render
from mcp_server.tools.base import READ, read

GROUPS = ("actor_kind", "kind", "good", "ship", "actor_id", "hour")


def _tail(limit: int):
    """A shape keeping the newest `limit` points of an oldest-first list."""
    def shape(points: list[dict[str, Any]]) -> list[Any]:
        if limit <= 0 or len(points) <= limit:
            return points
        return [f"{len(points) - limit} earlier", *points[-limit:]]
    return shape


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def earnings(hours: float | None = None, detail: bool = False, limit: int = 10) -> str:
        """Credits earned and spent: total, per ship, per operation/job, per kind of movement (the ledger). `hours`:
        only the last so many (default all time)."""
        return await read(hq, "/earnings", params={"hours": hours}, detail=detail, limit=limit)

    @mcp.tool(annotations=READ)
    async def earnings_rates(hours: float | None = None, limit: int = DEFAULT_LIMIT) -> str:
        """Net credits per hour per ship, best first (`hours`: window, default all time)."""
        return await read(hq, "/earnings/rates", params={"hours": hours}, limit=limit)

    @mcp.tool(annotations=READ)
    async def ledger(group: list[str] | None = None, since: str | None = None, until: str | None = None,
                     hours: float | None = None, limit: int = DEFAULT_LIMIT) -> str:
        """Credit movements. With `group` (any of actor_kind, kind, good, ship, actor_id, hour) sums per those keys
        (income, spending, net), best net first; `since`/`until` are ISO times. Without: the newest entries."""
        params: dict[str, Any] = {"group": group, "since": since, "until": until, "hours": hours,
                                  "limit": None if group else limit}
        return await read(hq, "/ledger", params=params, limit=limit, detail=False)

    @mcp.tool(annotations=READ)
    async def price_history(market: str | None = None, good: str | None = None, system: str | None = None,
                            hours: float | None = None, limit: int = 40) -> str:
        """Prices one market read showed, oldest first: how a good's price moves. Filter by `market` (waypoint),
        `good`, `system`, last `hours`; the newest `limit` points are returned."""
        params = {"market": market, "good": good, "system": system, "hours": hours, "limit": 5000}
        return render(await hq.request("GET", "/price-history", params=params), limit=0, shape=_tail(limit))

    @mcp.tool(annotations=READ)
    async def api_usage(minutes: int = 60, detail: bool = False) -> str:
        """HQ's API requests over the last `minutes`: per minute (average, peak) against the rate limit, by priority,
        by source (operation kind), status, queue time."""
        return await read(hq, "/requests/summary", params={"minutes": minutes}, detail=detail)
