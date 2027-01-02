"""`HqClient`'s reads of what HQ computes: site ranks, flight times, the survey tour, trade rates and the budget."""
from typing import Any

from scripts.common.api import computed, envelopes
from scripts.common.api.history import HistoryReads


class HqComputedReads(HistoryReads):
    async def extraction_sites(self, system: str, mode: str, ships: list[str] | None = None,
                               drift: bool = False) -> list[computed.SiteRank]:
        """The sites of `mode`, best value first, as cached `ships` (with `drift`: DRIFTing out) reach them."""
        ships = ships or []
        return await self._get(f"/systems/{system}/extraction-sites", list[computed.SiteRank], mode=mode,
                               ships=ships, drift=ships if drift else [], order="value")

    async def flight_times(self, system: str, ships: list[str], sites: list[str],
                           drift: bool = False) -> list[computed.FlightTime]:
        """Each cached ship's flight to each site; neither list may be empty."""
        return await self._get(f"/systems/{system}/flight-times", list[computed.FlightTime], ship=ships, site=sites,
                               drift=drift)

    async def survey_tour(self, ship: str, **params: Any) -> computed.SurveyTour:
        """Whether the `survey_sites` job would take `ship` (params `drift`, `within`, `near`, `relocation`)."""
        return await self._get(f"/fleet/ships/{ship}/survey-tour", computed.SurveyTour, **params)

    async def ship_specs(self) -> dict[str, computed.ShipSpec]:
        return await self._get("/ship-types/specs", dict[str, computed.ShipSpec])

    async def ship_type_prices(self, ship_type: str) -> list[envelopes.ShipPrice]:
        """Every known price of `ship_type`, in any system, cheapest first."""
        return await self._get(f"/ship-types/{ship_type}/prices", list[envelopes.ShipPrice])

    async def trade_rate(self, system: str, speed: int, cargo: int, fuel_capacity: int, max_age: float) -> float:
        """The best route's credits per hour for a ship of this spec (0: none pays)."""
        found = await self._get(f"/systems/{system}/trade-rate", computed.TradeRate, speed=speed, cargo=cargo,
                                fuel_capacity=fuel_capacity, max_age=max_age)
        return found.credits_per_hour

    async def unit_price(self, system: str, kinds: list[str]) -> float | None:
        return (await self._get("/budget/unit-price", computed.UnitPrice, system=system, kinds=kinds)).per_unit

    async def budget_room(self, key: str, kind: str) -> int | None:
        """What funding request `key` of `kind` could hold reserved now."""
        return (await self._get("/budget/room", computed.Room, key=key, kind=kind)).room

    async def source_waits(self, minutes: int) -> dict[str, float]:
        """Actor kind -> its requests' average wait in HQ's scheduler over the last `minutes`."""
        found = await self._get("/requests/summary", computed.RequestUse, minutes=minutes)
        return {source: use.wait_avg for source, use in found.by_source.items() if use.requests}

    async def min_stop_profit(self) -> int:
        return (await self._get("/settings/trading", computed.TradingSettings)).min_stop_profit

    async def request_share(self, minutes: int) -> float:
        """The share of the request limit used in the last `minutes`."""
        return (await self._get("/requests/summary", computed.RequestUse, minutes=minutes)).limit_share_avg
