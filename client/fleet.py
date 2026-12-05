from client.httpx_wrapping.internal_client import InternalClient
from models import api


class Fleet:
    """Fleet endpoints: ships, navigation, cargo, trading, extraction, scanning and refits.

    Contract negotiation (``/my/ships/{ship}/negotiate/contract``) lives on ``Contracts.negotiate_contract``.
    """

    def __init__(self, client: InternalClient):
        self._client = client

    # Ships

    async def list_ships(self, count: int | None = None) -> list[api.Ship]:
        return await self._client.get_paginated_list(api.Ship, "/my/ships", max_count=count)

    async def get_ship(self, ship_symbol: str) -> api.Ship:
        return await self._client.get(api.Ship, _ship_url(ship_symbol))

    async def purchase_ship(self, ship_type: api.ShipType | str, waypoint_symbol: str) -> api.PurchaseShipResponse:
        """Buy a ship at a shipyard. One of your ships must be at that waypoint."""
        req = api.PurchaseShipRequest(shipType=ship_type, waypointSymbol=waypoint_symbol)
        return await self._client.post(api.PurchaseShipResponse, "/my/ships", req)

    # Navigation

    async def orbit(self, ship_symbol: str) -> api.ShipNav:
        response = await self._client.post(api.OrbitShipResponse, f"{_ship_url(ship_symbol)}/orbit")
        return response.nav

    async def dock(self, ship_symbol: str) -> api.ShipNav:
        response = await self._client.post(api.DockShipResponse, f"{_ship_url(ship_symbol)}/dock")
        return response.nav

    async def navigate(self, ship_symbol: str, waypoint_symbol: str) -> api.NavigateShipResponse:
        """Fly to a waypoint in the same system. The ship must be in orbit."""
        req = api.NavigateShipRequest(waypointSymbol=waypoint_symbol)
        return await self._client.post(api.NavigateShipResponse, f"{_ship_url(ship_symbol)}/navigate", req)

    async def warp(self, ship_symbol: str, waypoint_symbol: str) -> api.WarpShipResponse:
        """Warp to a waypoint in another system. Needs a warp drive."""
        req = api.WarpShipRequest(waypointSymbol=waypoint_symbol)
        return await self._client.post(api.WarpShipResponse, f"{_ship_url(ship_symbol)}/warp", req)

    async def jump(self, ship_symbol: str, waypoint_symbol: str) -> api.JumpShipResponse:
        """Jump from the jump gate the ship is at to a connected jump gate."""
        req = api.JumpShipRequest(waypointSymbol=waypoint_symbol)
        return await self._client.post(api.JumpShipResponse, f"{_ship_url(ship_symbol)}/jump", req)

    async def get_nav(self, ship_symbol: str) -> api.ShipNav:
        return await self._client.get(api.ShipNav, f"{_ship_url(ship_symbol)}/nav")

    async def set_flight_mode(self, ship_symbol: str,
                              flight_mode: api.ShipNavFlightMode | str) -> api.PatchShipNavResponse:
        req = api.PatchShipNavRequest(flightMode=flight_mode)
        return await self._client.patch(api.PatchShipNavResponse, f"{_ship_url(ship_symbol)}/nav", req)

    async def refuel(self, ship_symbol: str, units: int | None = None,
                     from_cargo: bool | None = None) -> api.RefuelShipResponse:
        """Refuel at a marketplace that sells fuel; to full unless ``units`` is given. ``units`` are fuel units."""
        req = api.RefuelShipRequest(units=units, fromCargo=from_cargo)
        return await self._client.post(api.RefuelShipResponse, f"{_ship_url(ship_symbol)}/refuel", req)

    async def get_cooldown(self, ship_symbol: str) -> api.Cooldown | None:
        """The ship's current cooldown, or ``None`` when it has none."""
        return await self._client.get(api.Cooldown, f"{_ship_url(ship_symbol)}/cooldown")

    # Cargo and trading

    async def get_cargo(self, ship_symbol: str) -> api.ShipCargo:
        return await self._client.get(api.ShipCargo, f"{_ship_url(ship_symbol)}/cargo")

    async def purchase_cargo(self, ship_symbol: str, trade_symbol: api.TradeSymbol | str,
                             units: int) -> api.PurchaseCargoResponse:
        req = api.PurchaseCargoRequest(symbol=trade_symbol, units=units)
        return await self._client.post(api.PurchaseCargoResponse, f"{_ship_url(ship_symbol)}/purchase", req)

    async def sell_cargo(self, ship_symbol: str, trade_symbol: api.TradeSymbol | str,
                         units: int) -> api.SellCargoResponse:
        req = api.SellCargoRequest(symbol=trade_symbol, units=units)
        return await self._client.post(api.SellCargoResponse, f"{_ship_url(ship_symbol)}/sell", req)

    async def jettison(self, ship_symbol: str, trade_symbol: api.TradeSymbol | str, units: int) -> api.ShipCargo:
        req = api.JettisonRequest(symbol=trade_symbol, units=units)
        response = await self._client.post(api.JettisonResponse, f"{_ship_url(ship_symbol)}/jettison", req)
        return response.cargo

    async def transfer_cargo(self, ship_symbol: str, target_ship_symbol: str, trade_symbol: api.TradeSymbol | str,
                             units: int) -> api.TransferCargoResponse:
        """Move cargo to another of your ships at the same waypoint."""
        req = api.TransferCargoRequest(tradeSymbol=trade_symbol, units=units, shipSymbol=target_ship_symbol)
        return await self._client.post(api.TransferCargoResponse, f"{_ship_url(ship_symbol)}/transfer", req)

    # Extraction and refining

    async def create_survey(self, ship_symbol: str) -> api.CreateSurveyResponse:
        return await self._client.post(api.CreateSurveyResponse, f"{_ship_url(ship_symbol)}/survey")

    async def extract(self, ship_symbol: str, survey: api.Survey | None = None) -> api.ExtractResourcesResponse:
        """Extract resources at the ship's waypoint, targeting a survey's deposits when one is given."""
        if survey is None:
            return await self._client.post(api.ExtractResourcesResponse, f"{_ship_url(ship_symbol)}/extract")
        response = await self._client.post(api.ExtractResourcesWithSurveyResponse,
                                           f"{_ship_url(ship_symbol)}/extract/survey", survey)
        return api.ExtractResourcesResponse.model_validate(response.model_dump())

    async def siphon(self, ship_symbol: str) -> api.SiphonResourcesResponse:
        return await self._client.post(api.SiphonResourcesResponse, f"{_ship_url(ship_symbol)}/siphon")

    async def refine(self, ship_symbol: str, produce: api.ShipRefineRequestProduce | str) -> api.ShipRefineResponse:
        req = api.ShipRefineRequest(produce=produce)
        return await self._client.post(api.ShipRefineResponse, f"{_ship_url(ship_symbol)}/refine", req)

    # Charting and scanning

    async def create_chart(self, ship_symbol: str) -> api.CreateChartResponse:
        return await self._client.post(api.CreateChartResponse, f"{_ship_url(ship_symbol)}/chart")

    async def scan_systems(self, ship_symbol: str) -> api.CreateShipSystemScanResponse:
        return await self._client.post(api.CreateShipSystemScanResponse, f"{_ship_url(ship_symbol)}/scan/systems")

    async def scan_waypoints(self, ship_symbol: str) -> api.CreateShipWaypointScanResponse:
        return await self._client.post(api.CreateShipWaypointScanResponse,
                                       f"{_ship_url(ship_symbol)}/scan/waypoints")

    async def scan_ships(self, ship_symbol: str) -> api.CreateShipShipScanResponse:
        return await self._client.post(api.CreateShipShipScanResponse, f"{_ship_url(ship_symbol)}/scan/ships")

    # Mounts and modules

    async def get_mounts(self, ship_symbol: str) -> list[api.ShipMount]:
        return await self._client.get(list[api.ShipMount], f"{_ship_url(ship_symbol)}/mounts")

    async def install_mount(self, ship_symbol: str, mount_symbol: str) -> api.InstallMountResponse:
        req = api.InstallMountRequest(symbol=mount_symbol)
        return await self._client.post(api.InstallMountResponse, f"{_ship_url(ship_symbol)}/mounts/install", req)

    async def remove_mount(self, ship_symbol: str, mount_symbol: str) -> api.RemoveMountResponse:
        req = api.RemoveMountRequest(symbol=mount_symbol)
        return await self._client.post(api.RemoveMountResponse, f"{_ship_url(ship_symbol)}/mounts/remove", req)

    async def get_modules(self, ship_symbol: str) -> list[api.ShipModule]:
        return await self._client.get(list[api.ShipModule], f"{_ship_url(ship_symbol)}/modules")

    async def install_module(self, ship_symbol: str, module_symbol: str) -> api.InstallShipModuleResponse:
        req = api.InstallShipModuleRequest(symbol=module_symbol)
        return await self._client.post(api.InstallShipModuleResponse,
                                       f"{_ship_url(ship_symbol)}/modules/install", req)

    async def remove_module(self, ship_symbol: str, module_symbol: str) -> api.RemoveShipModuleResponse:
        req = api.RemoveShipModuleRequest(symbol=module_symbol)
        return await self._client.post(api.RemoveShipModuleResponse,
                                       f"{_ship_url(ship_symbol)}/modules/remove", req)

    # Repair and scrap

    async def get_repair_price(self, ship_symbol: str) -> api.RepairTransaction:
        response = await self._client.get(api.GetRepairShipResponse, f"{_ship_url(ship_symbol)}/repair")
        return response.transaction

    async def repair(self, ship_symbol: str) -> api.RepairShipResponse:
        return await self._client.post(api.RepairShipResponse, f"{_ship_url(ship_symbol)}/repair")

    async def get_scrap_price(self, ship_symbol: str) -> api.ScrapTransaction:
        response = await self._client.get(api.GetScrapShipResponse, f"{_ship_url(ship_symbol)}/scrap")
        return response.transaction

    async def scrap(self, ship_symbol: str) -> api.ScrapShipResponse:
        return await self._client.post(api.ScrapShipResponse, f"{_ship_url(ship_symbol)}/scrap")


def _ship_url(ship_symbol: str) -> str:
    return f"/my/ships/{ship_symbol}"
