"""Market tools: one cached market, and which markets of a system export or import a good."""
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from mcp_server.client import HQClient
from mcp_server.compact import DEFAULT_LIMIT, render
from mcp_server.tools.base import READ, read
from mcp_server.tools.supply_chain import known_chain, made_from


def _symbols(items: list[dict[str, Any]] | None) -> list[str]:
    return [i["symbol"] for i in items or []]


def market_view(view: dict[str, Any], good: str | None = None) -> dict[str, Any]:
    """A cached market: what it imports, exports, exchanges, and the last known trade goods."""
    market = view["market"]
    goods = [g for g in market.get("tradeGoods") or [] if good in (None, g["symbol"])]
    return {"market": view["symbol"], "imports": _symbols(market.get("imports")),
            "exports": _symbols(market.get("exports")), "exchange": _symbols(market.get("exchange")),
            "prices_at": view.get("prices_at"), "fetched_at": view.get("fetched_at"),
            "goods": [{"good": g["symbol"], "type": g["type"], "buy": g["purchasePrice"], "sell": g["sellPrice"],
                       "supply": g["supply"], "activity": g.get("activity"), "trade_volume": g["tradeVolume"]}
                      for g in goods]}  # buy: what a ship pays here; sell: what the market pays a ship


def finder(role: str, good: str):
    def shape(views: list[dict[str, Any]]) -> list[dict[str, Any]]:
        key = "exports" if role == "export" else "imports"
        found = [market_view(v, good) for v in views if good in _symbols(v["market"].get(key))]
        return [{k: m[k] for k in ("market", "prices_at", "goods")} for m in found]
    return shape


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def market(waypoint: str, good: str | None = None) -> str:
        """One cached market: imports, exports, exchange and the last known trade goods (`buy` = price we pay,
        `sell` = price we get, supply, activity, trade_volume, `prices_at` = when seen). `good`: only that one.
        `made_from`: per export, its supply-chain `inputs` and which of them this market imports."""
        view = await hq.request("GET", f"/markets/{waypoint}")
        shown = market_view(view, good)
        if (chain := await known_chain(hq)) is not None:
            shown["made_from"] = made_from(chain, shown["exports"], shown["imports"])
        return render(shown, limit=0)

    @mcp.tool(annotations=READ)
    async def markets(good: str, system: str | None = None, role: Literal["export", "import"] = "export",
                      limit: int = DEFAULT_LIMIT) -> str:
        """The cached markets that export (or import) `good`, with its last known price there. `system`: only that
        one; without, every cached system is searched."""
        if system is None:
            return await read(hq, "/markets", params={"good": good}, shape=finder(role, good), limit=limit)
        return await read(hq, f"/systems/{system}/markets", shape=finder(role, good), limit=limit)
