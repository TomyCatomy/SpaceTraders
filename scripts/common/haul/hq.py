"""`HaulHq`: the shared HQ client plus the reads and commands only this script makes, as its own types."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from scripts.common.api import HqClient, HqUnavailable


class Good(BaseModel):
    symbol: str
    type: str
    tradeVolume: int
    purchasePrice: int
    sellPrice: int


class MarketData(BaseModel):
    tradeGoods: list[Good] | None = None


class MarketRead(BaseModel):
    symbol: str
    market: MarketData
    prices_at: datetime | None = None


class Connection(BaseModel):
    gate: str
    system: str
    under_construction: bool | None = None
    cooldown: int
    jump_price: int
    price_known: bool = False


class Gate(BaseModel):
    system: str
    gate: str | None = None
    under_construction: bool | None = None
    connections: list[Connection] = []


class Point(BaseModel):
    symbol: str
    x: int
    y: int


class Place(BaseModel):
    system: str
    waypoint: str


class Hold(BaseModel):
    capacity: int
    units: int


class Vessel(BaseModel):
    """`GET /fleet/ships`."""
    symbol: str
    state: str
    operation_id: str | None = None
    operation_kind: str | None = None
    registration_role: str
    location: Place
    cargo: Hold


class Item(BaseModel):
    symbol: str
    units: int


class Inventory(BaseModel):
    inventory: list[Item] = []


class Engine(BaseModel):
    speed: int


class Nav(BaseModel):
    waypointSymbol: str


class Detail(BaseModel):
    nav: Nav
    engine: Engine
    cargo: Inventory


class Details(BaseModel):
    """`GET /fleet/details`: the ship as cached, kept current by every action's response."""
    ship: Detail


class Run(BaseModel):
    """`GET /actors/{id}`."""
    status: str
    last_error: str | None = None


class HaulHq(HqClient):
    async def ships(self) -> list[Vessel]:
        return await self._get("/fleet/ships", list[Vessel])

    async def detail(self, ship: str) -> Detail | None:
        found = await self._get("/fleet/details", list[Details], ship=ship)
        return found[0].ship if found else None

    async def market_reads_full(self, system: str) -> list[MarketRead]:
        return await self._get(f"/systems/{system}/markets", list[MarketRead]) or []

    async def gate(self, system: str) -> Gate | None:
        return await self._get(f"/systems/{system}/jump-gate", Gate)

    async def points(self, system: str) -> list[Point]:
        return await self._get(f"/systems/{system}/waypoints", list[Point]) or []

    async def run_of(self, actor_id: str) -> Run | None:
        try:
            return await self._get(f"/actors/{actor_id}", Run)
        except HqUnavailable as error:
            if "404" in str(error):
                return None
            raise

    async def start_leg(self, state: dict[str, Any]) -> tuple[str | None, str | None]:
        """(the new actor's id, why it was refused)."""
        status, data = await self._post("/actors", state)
        return (data.get("actor_id"), None) if status < 300 else (None, str(data.get("error")))

    async def hold(self, ships: list[str]) -> bool:
        return (await self._post("/fleet/ships/hold", {"ships": ships}))[0] < 300

    async def release(self, ships: list[str]) -> bool:
        return (await self._post("/fleet/ships/release", {"ships": ships}))[0] < 300

    async def want_reads(self, owner: str, reads: list[dict[str, Any]]) -> bool:
        """Replace `owner`'s timed reads. False: this HQ has no such route."""
        try:
            response = await self._http.put(f"/scouting/wanted/{owner}", json={"reads": reads})
        except Exception as error:
            raise HqUnavailable(f"PUT /scouting/wanted: {type(error).__name__}") from error
        if response.status_code in (404, 405):
            return False
        if response.status_code >= 300:
            raise HqUnavailable(f"PUT /scouting/wanted: {response.status_code}")
        return True

    async def _post(self, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            response = await self._http.post(path, json=body)
            return response.status_code, response.json()
        except Exception as error:  # a lost or unreadable reply: the next look shows whether it ran
            raise HqUnavailable(f"POST {path}: {type(error).__name__}") from error
