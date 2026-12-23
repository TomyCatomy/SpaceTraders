"""The shipyards: what each sells, and the cheapest known price of each ship type."""
from typing import TYPE_CHECKING

from scripts.startup.snapshot import Snapshot

if TYPE_CHECKING:
    from scripts.startup.observe import Observation


def observe_yards(obs: "Observation", snap: Snapshot) -> None:
    """The cached shipyards' ship types (`obs.yards`) and each type's cheapest price (`obs.prices`)."""
    sold = {view.symbol: [t.type for t in view.shipyard.shipTypes] for view in snap.shipyards}
    obs.yards = {yard: sold[yard] for yard in obs.shipyard_waypoints() if yard in sold}
    wanted = {t for types in obs.yards.values() for t in types}
    for price in snap.ship_prices:  # cheapest first
        if price.ship_type in wanted:
            obs.prices.setdefault(price.ship_type, price.purchase_price)
