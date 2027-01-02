"""`HaulHq`'s base layer for the timed reads' route."""
from typing import Any

from pydantic import BaseModel

from scripts.common.api import HqClient, HqUnavailable


class WantedStatus(BaseModel):
    market: str
    fresh: bool
    probe: str | None = None  # the probe sent there


class WantedView(BaseModel):
    reads: list[WantedStatus] = []


class WantedHq(HqClient):
    async def wanted_status(self) -> dict[str, WantedStatus]:
        """market -> how the read asked for stands."""
        view = await self._get("/scouting/wanted", WantedView)
        return {} if view is None else {r.market: r for r in view.reads}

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
