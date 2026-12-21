"""Shared helpers of the sell-here extraction tests: the extraction world plus a market on the gas giant's spot."""
from actors.extraction import ExtractionState, SiteSpec
from harness.fake_server import FakeServer
from support.extraction import A1, GAS, SIPHON, world

GM, GAS2 = "X1-TEST-GM", "X1-TEST-GAS2"


def sell_here_world() -> FakeServer:
    """`support.extraction.world()` plus GM (0, 60), a market at GAS's coordinates buying HYDROCARBON at 45 and
    LIQUID_HYDROGEN at 35, GAS2 (60, 60), a gas giant with no market within reach of selling there (B1 is 60 away),
    and D2, a second siphon drone (8 hold) at A1."""
    server = world()
    server.add_waypoint(GM, 0, 60)
    server.add_good(GM, "HYDROCARBON", "IMPORT", price=55, volume=10, sell=45)
    server.add_good(GM, "LIQUID_HYDROGEN", "IMPORT", price=45, volume=10, sell=35)
    server.add_gas_giant(GAS2, 60, 60, ["HYDROCARBON", "LIQUID_HYDROGEN"])
    server.add_ship("D2", A1, mounts=[SIPHON], cargo_capacity=8, fuel=100, fuel_capacity=100, speed=10,
                    role="EXCAVATOR", frame="FRAME_DRONE")
    return server


def here_site(**kwargs) -> SiteSpec:
    """GAS as a sell-here site of D1, selling at GM."""
    return SiteSpec(**{"waypoint": GAS, "mode": "SIPHON", "extractors": ["D1"], "sale": "here",
                       "sell_at": [GM], **kwargs})


def selling_here(sites: list[SiteSpec] | None = None, transports: tuple[str, ...] = (), max_trips: int | None = 1,
                 **kwargs) -> ExtractionState:
    return ExtractionState(sites=sites or [here_site()], transports=list(transports), max_trips=max_trips,
                           time_value=0.1, **kwargs)
