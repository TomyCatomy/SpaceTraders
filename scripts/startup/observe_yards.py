"""The shipyards: what each sells, and the cheapest known price of each ship type."""
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from scripts.startup.observe import Observation


def observe_yards(obs: "Observation", reader: Any) -> None:
    """The cached shipyards' ship types (`obs.yards`) and each type's cheapest price (`obs.prices`)."""
    for yard in obs.shipyard_waypoints():
        view = reader.shipyard(yard)
        if view is not None:
            obs.yards[yard] = [t.type for t in view.shipyard.shipTypes]
    for ship_type in {t for types in obs.yards.values() for t in types}:
        known = reader.ship_prices(ship_type, system=obs.system)
        if known:
            obs.prices[ship_type] = known[0].purchase_price
