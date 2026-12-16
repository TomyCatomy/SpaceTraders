"""Income tools: earnings, the grouped ledger, price history, API usage."""
from typing import Any

from mcp.server.mcpserver import MCPServer

from mcp_server.client import HQClient
from mcp_server.compact import DEFAULT_LIMIT, render
from mcp_server.tools.base import READ, read

GROUPS = ("actor_kind", "kind", "good", "ship", "actor_id", "operation_id", "hour")


def _newest(limit: int):
    """A shape for HQ's oldest-first points: consecutive repeats dropped (per market and good), the newest `limit`
    first, with `latest_at` per list and `collapsed` (unchanged reads folded into a point, per point and in all)."""
    def shape(points: list[dict[str, Any]]) -> dict[str, Any]:
        last: dict[tuple, tuple] = {}
        kept: list[dict[str, Any]] = []
        owner: dict[tuple, dict[str, Any]] = {}
        for p in points:
            state = (p["purchase_price"], p["sell_price"], p["supply"])
            key = (p["market"], p["good"])
            if last.get(key) != state:
                kept.append(p := dict(p))
                owner[key] = p
            else:
                owner[key]["collapsed"] = owner[key].get("collapsed", 0) + 1
            last[key] = state
        kept.reverse()
        out: dict[str, Any] = {"latest_at": kept[0]["at"] if kept else None,
                               "points": kept[:limit] if limit > 0 else kept,
                               "collapsed": len(points) - len(kept) or None}
        if limit > 0 and len(kept) > limit:
            out["older"] = len(kept) - limit
        return out
    return shape


def _outcomes(limit: int):
    """Rows as short lists under `cols`, the newest `limit`; the summary as it is."""
    cols = ["started", "kind", "operation", "ship", "status", "expected", "actual", "error_pct", "source", "hours"]

    def shape(body: dict[str, Any]) -> dict[str, Any]:
        rows = [[r["started_at"][:16], r["kind"], r["operation_id"], r["ship"], r["status"], r["expected"],
                 r["actual"], r["error_pct"], r["source"],
                 None if r["duration_seconds"] is None else round(r["duration_seconds"] / 3600, 2)]
                for r in body["rows"]]
        return {"summary": body["summary"], "cols": cols, "rows": [r for r in rows[:limit]],
                "older": max(len(rows) - limit, 0) or None}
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
                     hours: float | None = None, operation_id: str | None = None, ship: str | None = None,
                     good: str | None = None, kind: str | None = None, limit: int = DEFAULT_LIMIT) -> str:
        """Credit movements. With `group` (any of actor_kind, kind, good, ship, actor_id, operation_id, hour) sums per
        those keys (income, spending, net), best net first; `since`/`until` are ISO times. Without: the newest entries
        (`cut` says when more rows matched than `limit`). Filters: `operation_id`, `ship`, `good`, `kind`."""
        params: dict[str, Any] = {"group": group, "since": since, "until": until, "hours": hours, "ship": ship,
                                  "operation_id": operation_id, "good": good, "kind": kind}
        if group:
            return await read(hq, "/ledger", params=params, limit=limit)
        rows = await hq.request("GET", "/ledger", params={**params, "limit": min(max(limit, 1), 5000) + 1})
        cut = len(rows) > limit
        out: dict[str, Any] = {"entries": rows[:limit]}
        if cut:
            out["cut"] = f"more than {limit} rows match: older ones left out; raise limit or narrow the filters"
        return render(out, limit=0)

    @mcp.tool(annotations=READ)
    async def outcomes(kind: str | None = None, operation_id: str | None = None, since: str | None = None,
                       hours: float | None = None, limit: int = DEFAULT_LIMIT) -> str:
        """Opportunities we took, expected against actual profit: trade rounds, contracts, supply_market runs,
        extraction operations, gate builds and ship purchases. `summary` per kind (count, expected and actual sums,
        mean error %); rows newest first as [started, kind, operation, ship, status, expected, actual, error %,
        source, hours]. Filters: `kind`, `operation_id`, `since` (ISO) or last `hours`."""
        params = {"kind": kind, "operation_id": operation_id, "since": since, "hours": hours, "limit": 5000}
        return render(await hq.request("GET", "/opportunities/outcomes", params=params), limit=0,
                      shape=_outcomes(limit))

    @mcp.tool(annotations=READ)
    async def price_history(market: str | None = None, good: str | None = None, system: str | None = None,
                            hours: float | None = None, since: str | None = None, limit: int = 40) -> str:
        """Prices market reads showed, newest first, repeats of unchanged prices dropped: how a good's price moves.
        Filter by `market` (waypoint), `good`, `system`, last `hours` or `since` (ISO time); `latest_at` is the
        newest point's time; `collapsed` (per point and in all) counts the unchanged reads folded away."""
        params = {"market": market, "good": good, "system": system, "hours": hours, "since": since, "limit": 5000}
        return render(await hq.request("GET", "/price-history", params=params), limit=0, shape=_newest(limit))

    @mcp.tool(annotations=READ)
    async def api_usage(minutes: int = 60, detail: bool = False) -> str:
        """HQ's API requests over the last `minutes`: per minute (average, peak) against the rate limit, by priority,
        by source (operation kind), status, queue time."""
        return await read(hq, "/requests/summary", params={"minutes": minutes}, detail=detail)
