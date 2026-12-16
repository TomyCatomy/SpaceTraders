"""Income tools: earnings, the grouped ledger, price history, API usage."""
from typing import Any

from mcp.server.mcpserver import MCPServer

from mcp_server.client import HQClient
from mcp_server.compact import DEFAULT_LIMIT, render
from mcp_server.tools.base import READ, read

GROUPS = ("actor_kind", "kind", "good", "ship", "actor_id", "hour")


def _newest(limit: int):
    """A shape for HQ's oldest-first points: consecutive repeats dropped (per market and good), the newest `limit`
    first, with `latest_at` per list."""
    def shape(points: list[dict[str, Any]]) -> dict[str, Any]:
        last: dict[tuple, tuple] = {}
        kept = []
        for p in points:
            state = (p["purchase_price"], p["sell_price"], p["supply"])
            if last.get((p["market"], p["good"])) != state:
                kept.append(p)
            last[(p["market"], p["good"])] = state
        kept.reverse()
        out: dict[str, Any] = {"latest_at": kept[0]["at"] if kept else None,
                               "points": kept[:limit] if limit > 0 else kept}
        if limit > 0 and len(kept) > limit:
            out["older"] = len(kept) - limit
        return out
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
        """Prices market reads showed, newest first, repeats of unchanged prices dropped: how a good's price moves.
        Filter by `market` (waypoint), `good`, `system`, last `hours`; `latest_at` is the newest point's time."""
        params = {"market": market, "good": good, "system": system, "hours": hours, "limit": 5000}
        return render(await hq.request("GET", "/price-history", params=params), limit=0, shape=_newest(limit))

    @mcp.tool(annotations=READ)
    async def api_usage(minutes: int = 60, detail: bool = False) -> str:
        """HQ's API requests over the last `minutes`: per minute (average, peak) against the rate limit, by priority,
        by source (operation kind), status, queue time."""
        return await read(hq, "/requests/summary", params={"minutes": minutes}, detail=detail)
