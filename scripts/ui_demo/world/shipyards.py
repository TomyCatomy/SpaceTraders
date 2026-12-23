"""The three shipyards and the ship types they sell (also the specs the fleet is built from)."""
from scripts.ui_demo.world.geography import HOME
from scripts.ui_demo.world.specs import SPECS

YARDS = {
    "A2": [("SHIP_PROBE", 24_300), ("SHIP_LIGHT_SHUTTLE", 92_800), ("SHIP_LIGHT_HAULER", 318_500)],
    "C40": [("SHIP_MINING_DRONE", 43_900), ("SHIP_SURVEYOR", 36_200), ("SHIP_SIPHON_DRONE", 41_700)],
    "J60": [("SHIP_PROBE", 27_100), ("SHIP_HEAVY_FREIGHTER", 1_140_000), ("SHIP_EXPLORER", 782_000)],
}


def add_shipyards(server) -> None:
    for name, offers in YARDS.items():
        for ship_type, price in offers:
            server.add_shipyard(f"{HOME}-{name}", ship_type, price=price, price_step=900, **SPECS[ship_type])
