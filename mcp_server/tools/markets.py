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


def listed_as(market: dict[str, Any], good: str, role: str) -> str | None:
    """How the market lists `good` on the selling side (role export: exports, else exchange, else a trade good of
    type EXPORT / EXCHANGE) or the buying side (role import: imports, else a trade good of type IMPORT)."""
    sides = ("exports", "exchange") if role == "export" else ("imports",)
    for side in sides:
        if good in _symbols(market.get(side)):
            return side
    kinds = ("EXPORT", "EXCHANGE") if role == "export" else ("IMPORT",)
    goods = market.get("tradeGoods") or []
    typed = next((g["type"] for g in goods if g["symbol"] == good and g["type"] in kinds), None)
    return typed.lower() if typed else None


def finder(role: str, good: str):
    def shape(views: list[dict[str, Any]]) -> list[dict[str, Any]]:
        found = [(m, market_view(v, good)) for v in views if (m := listed_as(v["market"], good, role))]
        return [{"listed_as": how, **{k: m[k] for k in ("market", "prices_at", "goods")}} for how, m in found]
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
        """The cached markets that sell (export, exchange) or import `good`, with its last known price there
        (`listed_as`). `system`: only that one; without, every cached system is searched."""
        if system is None:
            return await read(hq, "/markets", params={"good": good}, shape=finder(role, good), limit=limit)
        return await read(hq, f"/systems/{system}/markets", shape=finder(role, good), limit=limit)
