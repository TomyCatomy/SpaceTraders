"""`HaulHq`'s base layer for the budget claims `GET /budget` lists, as far as the script reads them."""
from pydantic import BaseModel

from scripts.common.haul.wanted_hq import WantedHq


class Claimed(BaseModel):
    key: str
    owner: str | None = None
    waiting: str | None = None


class Claims(BaseModel):
    """`GET /budget`."""
    claims: list[Claimed] = []


class BudgetHq(WantedHq):
    async def budget_claims(self) -> Claims:
        return await self._get("/budget", Claims) or Claims()
