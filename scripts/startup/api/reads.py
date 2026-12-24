"""The GET side of `HqClient`: one method per thing the script looks at. None / empty: HQ has not read it."""
from datetime import datetime
from typing import Any

import httpx
from pydantic import TypeAdapter

from scripts.startup.api import computed, envelopes, game
from scripts.startup.api.views import AgentRead, DispatcherView

TIMEOUT = 120.0  # seconds of real time


class HqUnavailable(Exception):
    """HQ did not answer a read: the look is given up."""


class HqReads:
    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None):
        # trust_env off: HQ is on this machine, never behind a proxy
        self._http = httpx.AsyncClient(base_url=base_url, transport=transport, timeout=TIMEOUT, trust_env=False)

    async def _get(self, path: str, shape: Any, /, **params: Any) -> Any:
        """The answer as `shape`; None for 404 `not_cached`."""
        try:
            response = await self._http.get(path, params=params)
        except httpx.TransportError as error:
            raise HqUnavailable(f"GET {path}: {type(error).__name__}") from error
        if response.status_code == 404 and response.json().get("code") == "not_cached":
            return None
        if not response.is_success:
            raise HqUnavailable(f"GET {path}: {response.status_code} {response.text[:200]}")
        return TypeAdapter(shape).validate_python(response.json())

    async def observation(self) -> DispatcherView:
        return await self._get("/observation", DispatcherView)

    async def agent(self) -> AgentRead | None:
        return await self._get("/agent", AgentRead)

    async def waypoints(self, system: str) -> list[game.Waypoint] | None:
        """The home system's complete list, if cached."""
        return await self._get(f"/systems/{system}/waypoints", list[game.Waypoint]) or None

    async def waypoints_with_trait(self, system: str, trait: str) -> list[game.Waypoint]:
        return await self._get(f"/systems/{system}/waypoints", list[game.Waypoint], trait=trait)

    async def shipyards(self, system: str) -> list[envelopes.ShipyardRead]:
        return await self._get(f"/systems/{system}/shipyards", list[envelopes.ShipyardRead])

    async def ship_prices(self, system: str) -> list[envelopes.ShipPrice]:
        """Every known ship price in `system`, cheapest first."""
        return await self._get(f"/systems/{system}/ship-prices", list[envelopes.ShipPrice])

    async def construction(self, waypoint: str) -> game.Construction | None:
        system = waypoint.rsplit("-", 1)[0]
        return await self._get(f"/systems/{system}/waypoints/{waypoint}/construction", game.Construction)

    async def connections(self, system: str) -> list[str] | None:
        """The gates `system`'s gate connects to; None if it was never read."""
        gate = await self._get(f"/systems/{system}/jump-gate", envelopes.Gate)
        return [c.gate for c in gate.connections] if gate.connections_read else None

    async def surveys(self, system: str) -> list[game.Survey]:
        """The surveys valid now."""
        return await self._get("/surveys", list[game.Survey], system=system)

    async def supply_chain(self) -> game.SupplyChain | None:
        """As last read (never fetched for this)."""
        return await self._get("/supply-chain", envelopes.SupplyChainRead, cached=True)

    async def markets(self, system: str) -> list[game.Market]:
        """Every cached market of `system`, by symbol."""
        return [r.market for r in await self._get(f"/systems/{system}/markets", list[envelopes.MarketRead])]

    async def contracts(self) -> list[game.Contract]:
        return [r.contract for r in await self._get("/contracts", list[envelopes.ContractRead])]

    async def prices(self, system: str) -> list[game.Price]:
        return await self._get(f"/systems/{system}/prices", list[game.Price])

    async def contract_outcomes(self) -> list[game.Outcome]:
        rows = await self._get("/opportunities/outcomes", dict[str, Any], kind="contract", limit=5000)
        return TypeAdapter(list[game.Outcome]).validate_python(rows["rows"])

    async def trade_rounds(self, operation_id: str, since: datetime) -> list[game.TradeRound]:
        """The pool's trade rounds started from `since` on."""
        rows = await self._get("/opportunities/outcomes", dict[str, Any], kind="trade", operation_id=operation_id,
                               since=since.isoformat(), limit=5000)
        return TypeAdapter(list[game.TradeRound]).validate_python(rows["rows"])

    async def ship_speed(self, symbol: str) -> int | None:
        """The cached ship's engine speed; None if it was never read."""
        found = await self._get("/fleet/details", list[envelopes.ShipRead], ship=symbol)
        return found[0].ship.engine.speed if found else None

    async def ship_details(self, symbols: list[str]) -> list[envelopes.ShipState]:
        """The cached ships of `symbols` (ones never read are left out)."""
        return [r.ship for r in await self._get("/fleet/details", list[envelopes.ShipStateRead], ship=symbols)]

    async def scout_plan(self, system: str, refresh: float, floor: int, ceiling: int) -> computed.ScoutPlan:
        return await self._get(f"/systems/{system}/scout-plan", computed.ScoutPlan, refresh=refresh, floor=floor,
                               ceiling=ceiling)
