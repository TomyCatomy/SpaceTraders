"""`ExpandHq`: the shared HQ client plus the reads only this script makes, as its own types."""
import asyncio
from datetime import datetime
from typing import Any

from scripts.common.api import HqClient, HqUnavailable
from scripts.expand.hq_views import (
    Actor,
    Connection,
    EndedOrder,
    ExploreView,
    Gate,
    Hold,
    Incoming,
    IntraRoute,
    IntraRoutes,
    Leg,
    Member,
    Operation,
    Order,
    ProbeView,
    Ranking,
    Route,
    Routes,
    SystemView,
    Trades,
    Waterline,
)

TRIES = 3  # of a read HQ answers with a 500: its cache snapshot races with a write now and then
RETRY_SECONDS = 0.5

__all__ = [
    "Actor", "Connection", "EndedOrder", "ExpandHq", "ExploreView", "Gate", "Hold", "Incoming", "IntraRoute",
    "IntraRoutes", "Leg", "Member", "Operation", "Order", "ProbeView", "Route", "Routes", "SystemView",
]


class ExpandHq(HqClient):
    async def _get(self, path: str, shape: Any, /, **params: Any) -> Any:
        for _ in range(TRIES - 1):
            try:
                return await super()._get(path, shape, **params)
            except HqUnavailable as error:
                if not str(error).startswith(f"GET {path}: 500 "):
                    raise
                await asyncio.sleep(RETRY_SECONDS)
        return await super()._get(path, shape, **params)

    async def incoming_holds(self) -> list[int]:
        """The cargo capacity of each ship being handed over."""
        return [s.cargo.capacity for s in await self._get("/fleet/ships", list[Incoming], state="incoming")]

    async def ordered_types(self) -> set[str]:
        """The ship types of the running orders."""
        return {kind for a in await self._get("/actors", list[Actor], kind="buy_ships") for kind in a.state.order}

    async def ship_orders(self) -> list[EndedOrder]:
        """Every ship order, the finished ones too."""
        return await self._get("/ships/orders", list[EndedOrder], finished=True)

    async def explorations(self) -> list[ExploreView]:
        return await self._get("/explore", list[ExploreView])

    async def waterline(self) -> Waterline | None:
        """The latest addition to the ranked market reads (None: they are not ranked, or none yet)."""
        return (await self._get("/scouting/ranking", Ranking, minutes=5)).latest

    async def operations_of(self, kind: str, finished: bool = False) -> list[Operation]:
        """Running operations of `kind` (`finished`: the ended ones too), oldest first."""
        return await self._get("/operations", list[Operation], kind=kind, finished=finished)

    async def operation_params(self, operation_id: str) -> dict[str, Any]:
        return (await self._get(f"/operations/{operation_id}", Operation)).params

    async def connections(self, system: str) -> list[str]:
        """The built gates `system`'s gate connects to (none if it was never read)."""
        gate = await self._get(f"/systems/{system}/jump-gate", Gate)
        return [] if gate is None else [c.gate for c in gate.connections if c.under_construction is not True]

    async def inter_routes(self, limit: int) -> list[Route]:
        """The best trade routes between known systems, from cached prices."""
        return (await self._get("/prospects/trade", Routes, kind="inter", limit=limit)).routes

    async def intra_routes(self, system: str, speed: int, cargo: int, fuel_capacity: int,
                           max_age: float) -> list[IntraRoute]:
        """`system`'s routes for a ship of this spec, best first, from cached prices. `max_jumps` 1: HQ plans every
        linked system before it keeps the ones within, and the default of 2 takes twice as long."""
        return (await self._get("/prospects/trade", IntraRoutes, system=system, kind="intra", limit=50, speed=speed,
                                cargo=cargo, fuel_capacity=fuel_capacity, max_age=max_age, max_jumps=1)).routes

    async def trade_net(self, since: datetime) -> int:
        """Sales less purchases of the trades completed since `since` (fuel and jumps apart)."""
        return (await self._get("/trades", Trades, since=since.isoformat(), limit=0)).totals.net

    async def ledger_net(self, since: datetime | None = None,
                         without: tuple[str, ...] = ()) -> dict[str, tuple[int, int]]:
        """kind -> (net credits, units) of the ledger since `since` (None: all of it), `without` those actor kinds."""
        found: dict[str, tuple[int, int]] = {}
        for g in await self.ledger_groups("actor_kind", "kind", since=since):
            if g.keys["actor_kind"] not in without:
                net, units = found.get(g.keys["kind"], (0, 0))
                found[g.keys["kind"]] = (net + g.net, units + g.units)
        return found
