"""The ledger and price history as HQ answers them, and the reads that fetch them."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel, TypeAdapter

from scripts.startup.api.reads import HqReads

LEDGER_PAGE = 5000  # the most HQ answers at once
PRICE_PAGE = 20000


class LedgerEntry(BaseModel):
    at: datetime
    kind: str
    amount: int  # + earned, - spent
    ship: str | None
    good: str | None
    units: int
    waypoint: str | None
    actor_id: str | None
    actor_kind: str | None
    operation_id: str | None = None


class LedgerGroup(BaseModel):
    keys: dict[str, str | None]
    units: int
    net: int
    first_at: datetime
    last_at: datetime


class PricePoint(BaseModel):
    market: str
    good: str
    at: datetime
    purchase_price: int
    trade_volume: int


class MarketReads(BaseModel):
    market: str
    reads: int
    span_seconds: float
    unchanged: bool


class PriceNow(BaseModel):
    price: float


class HistoryReads(HqReads):
    async def ledger(self, **filters: Any) -> list[LedgerEntry]:
        """Every movement matching HQ's `/ledger` filters, newest first."""
        return await self._pages("/ledger", list[LedgerEntry], LEDGER_PAGE, _plain(filters))

    async def ledger_groups(self, *group: str, **filters: Any) -> list[LedgerGroup]:
        answer = await self._get("/ledger", dict[str, Any], group=list(group), **_plain(filters))
        return TypeAdapter(list[LedgerGroup]).validate_python(answer["rows"])

    async def price_history(self, market: str, good: str, since: datetime | None = None) -> list[PricePoint]:
        """Every read of `good` at `market`, oldest first."""
        filters = _plain({"market": market, "good": good, "since": since})
        return await self._pages("/price-history", list[PricePoint], PRICE_PAGE, filters, oldest_first=True)

    async def price_lows(self, system: str, since: datetime) -> dict[str, int]:
        return await self._get("/price-history/lows", dict[str, int], system=system, **_plain({"since": since}))

    async def market_reads(self, system: str, since: datetime, last: int) -> list[MarketReads]:
        return await self._get("/price-history/reads", list[MarketReads], system=system, last=last,
                               **_plain({"since": since}))

    async def price_now(self, market: str, good: str, step: float) -> float | None:
        found = await self._get(f"/goods/{good}/price-now", PriceNow, market=market, step=step)
        return None if found is None else found.price

    async def _pages(self, path: str, shape: Any, size: int, filters: dict, oldest_first: bool = False) -> list:
        rows: list = []
        while True:
            page = await self._get(path, shape, limit=size, offset=len(rows), **filters)
            rows = page + rows if oldest_first else rows + page
            if len(page) < size:
                return rows


def _plain(filters: dict[str, Any]) -> dict[str, Any]:
    """The query parameters: unset ones left out, times as ISO 8601."""
    return {k: v.isoformat() if isinstance(v, datetime) else v for k, v in filters.items() if v is not None}
