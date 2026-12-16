"""Fleet tools: ships and their states, hold and release, buy orders."""
from typing import Any

from mcp.server.mcpserver import MCPServer

from mcp_server import views
from mcp_server.client import HQClient
from mcp_server.compact import DEFAULT_LIMIT
from mcp_server.tools.base import READ, WRITE, read, send


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def ships(state: str | None = None, operation_id: str | None = None, system: str | None = None,
                    limit: int = DEFAULT_LIMIT, detail: bool = False) -> str:
        """Ships with state (idle, working, incoming, held), operation, role, place, fuel, cargo. Filters: `state`,
        `operation_id`, `system`."""
        params = {"state": state, "operation": operation_id, "system": system}
        return await read(hq, "/fleet/ships", params=params, detail=detail, limit=limit, shape=views.ships)

    @mcp.tool(annotations=READ)
    async def ship(ship: str) -> str:
        """One ship in full: state, operation, role, place, fuel, cargo, mounts (mining laser vs gas siphon), and the
        requests that fit it now (`actions`)."""
        return await read(hq, f"/fleet/ships/{ship}", detail=False)

    @mcp.tool(annotations=WRITE)
    async def hold_ships(ships: list[str], detail: bool = False) -> str:
        """Keep idle ships from automation until released. Working or incoming ships are refused."""
        return await send(hq, "POST", "/fleet/ships/hold", json={"ships": ships}, detail=detail)

    @mcp.tool(annotations=WRITE)
    async def release_ships(ships: list[str], detail: bool = False) -> str:
        """Give held ships back to automation (held -> idle)."""
        return await send(hq, "POST", "/fleet/ships/release", json={"ships": ships}, detail=detail)

    @mcp.tool(annotations=WRITE)
    async def buy_ships(ship_type: str, count: int = 1, then: Any = None, order: dict[str, Any] | None = None) -> str:
        """Order `count` ships of `ship_type` at the cheapest known yard. `then`: what each is for ({"hold": true},
        {"job": kind, "params": {...}}, {"actor": operation_id, "role": ...}), one for all or a list per ship.
        `order`: further fields of POST /ships/buy (shipyard, system, delivery, deliver_to, max_unit_price, jump)."""
        body = {"ship_type": ship_type, "count": count, **({"then": then} if then is not None else {}), **(order or {})}
        return await send(hq, "POST", "/ships/buy", json=body)

    @mcp.tool(annotations=READ)
    async def ship_orders(finished: bool = False) -> str:
        """Running ship purchase orders, each bought ship with what it was handed to (`finished`: also past ones)."""
        return await read(hq, "/ships/orders", params={"finished": finished or None})
