"""A leg as the actor HQ runs: travel through the gates, then buy with a price ceiling, or sell there."""
from typing import Any

from scripts.common.haul.model import Leg


def _travel(ship: str, dest: str, via: tuple[str, ...]) -> dict[str, Any]:
    return {"kind": "travel", "ship": ship, "dest": dest, "dock": True, "allow_burn": True, "allow_jump": True,
            "via": list(via)}


def _sequence(ship: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": "sequence", "ship": ship, "ahead": True, "steps": steps}  # freighters before the small traders


def buy_order(ship: str, leg: Leg) -> dict[str, Any]:
    buys = [{"kind": "acquire_buy", "ship": ship, "good": lot.good, "units": lot.units, "at": leg.buy,
             "stop_above": lot.ceiling, "burn": True} for lot in leg.lots]
    return _sequence(ship, [_travel(ship, leg.buy, leg.via_buy), *buys])


def sell_order(ship: str, leg: Leg) -> dict[str, Any]:
    sell = {"kind": "sell_cargo", "ship": ship, "markets": [leg.sell], "burn": True}
    return _sequence(ship, [_travel(ship, leg.sell, leg.via_sell), sell])
