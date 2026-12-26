"""`ExpandHq`: the shared HQ client plus the reads only this script makes, as its own types."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from scripts.common.api import HqClient


class SystemView(BaseModel):
    system: str
    claimed_by: str
    depth: int
    reached: bool
    first_read_complete: bool | None = None


class ProbeView(BaseModel):
    ship: str
    system: str
    role: str
    step: str
    supply: int = 0


class ExploreView(BaseModel):
    """`GET /explore`."""
    actor_id: str
    systems: list[SystemView]
    probes: list[ProbeView]
    frontier: list[str]
    bought: int = 0
    spent: int = 0
    waiting: str | None = None


class Member(BaseModel):
    ship: str
    role: str


class Operation(BaseModel):
    id: str
    kind: str
    status: str
    ships: list[Member] = []
    params: dict[str, Any] = {}
    labels: list[str] = []


class Route(BaseModel):
    description: str
    credits_per_hour: float


class Routes(BaseModel):
    routes: list[Route]


class Leg(BaseModel):
    good: str
    buy_market: str
    sell_market: str
    units: int
    buy_volume: int
    sell_volume: int
    cost: int
    revenue: int
    fuel_cost: int


class IntraRoute(BaseModel):
    credits_per_hour: float
    cycle_seconds: float  # there and back
    plan: Leg


class IntraRoutes(BaseModel):
    routes: list[IntraRoute]


class Connection(BaseModel):
    gate: str


class Gate(BaseModel):
    connections: list[Connection]


class Hold(BaseModel):
    capacity: int


class Incoming(BaseModel):
    cargo: Hold


class Order(BaseModel):
    order: dict[str, int] = {}


class Actor(BaseModel):
    state: Order


class ExpandHq(HqClient):
    async def incoming_holds(self) -> list[int]:
        """The cargo capacity of each ship being handed over."""
        return [s.cargo.capacity for s in await self._get("/fleet/ships", list[Incoming], state="incoming")]

    async def ordered_types(self) -> set[str]:
        """The ship types of the running orders."""
        return {kind for a in await self._get("/actors", list[Actor], kind="buy_ships") for kind in a.state.order}

    async def explorations(self) -> list[ExploreView]:
        return await self._get("/explore", list[ExploreView])

    async def operations_of(self, kind: str, finished: bool = False) -> list[Operation]:
        """Running operations of `kind` (`finished`: the ended ones too), oldest first."""
        return await self._get("/operations", list[Operation], kind=kind, finished=finished)

    async def operation_params(self, operation_id: str) -> dict[str, Any]:
        return (await self._get(f"/operations/{operation_id}", Operation)).params

    async def connections(self, system: str) -> list[str]:
        """The gates `system`'s gate connects to (none if it was never read)."""
        gate = await self._get(f"/systems/{system}/jump-gate", Gate)
        return [] if gate is None else [c.gate for c in gate.connections]

    async def inter_routes(self, limit: int) -> list[Route]:
        """The best trade routes between known systems, from cached prices."""
        return (await self._get("/prospects/trade", Routes, kind="inter", limit=limit)).routes

    async def intra_routes(self, system: str, speed: int, cargo: int, fuel_capacity: int,
                           max_age: float) -> list[IntraRoute]:
        """`system`'s routes for a ship of this spec, best first, from cached prices."""
        return (await self._get("/prospects/trade", IntraRoutes, system=system, kind="intra", limit=50, speed=speed,
                                cargo=cargo, fuel_capacity=fuel_capacity, max_age=max_age)).routes

    async def ledger_net(self, since: datetime | None = None,
                         without: tuple[str, ...] = ()) -> dict[str, tuple[int, int]]:
        """kind -> (net credits, units) of the ledger since `since` (None: all of it), `without` those actor kinds."""
        found: dict[str, tuple[int, int]] = {}
        for g in await self.ledger_groups("actor_kind", "kind", since=since):
            if g.keys["actor_kind"] not in without:
                net, units = found.get(g.keys["kind"], (0, 0))
                found[g.keys["kind"]] = (net + g.net, units + g.units)
        return found
