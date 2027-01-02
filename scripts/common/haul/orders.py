"""A leg as the actors HQ runs: travel through the gates, then buy with a price ceiling; or travel and read the market,
then one sale transaction an order, the market read after each (`sale.py` decides on the next)."""
import math
from typing import Any

from scripts.common.haul.budget import tag
from scripts.common.haul.model import Leg, system_of


def _travel(ship: str, dest: str, via: tuple[str, ...]) -> dict[str, Any]:
    return {"kind": "travel", "ship": ship, "dest": dest, "dock": True, "allow_burn": True, "allow_jump": True,
            "via": list(via)}


def _sequence(ship: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": "sequence", "ship": ship, "ahead": True, "steps": steps}  # freighters before the small traders


def buy_order(ship: str, leg: Leg, tagged: bool = False) -> dict[str, Any]:
    """`tagged`: each purchase draws from the haul budget."""
    steps = []
    for market, via in [(leg.buy, leg.via_buy), *((m, ()) for m in leg.more)]:
        steps.append(_travel(ship, market, via))
        steps += [{"kind": "acquire_buy", "ship": ship, "good": lot.good, "units": lot.units, "at": market,
                   "stop_above": lot.ceiling, "burn": True, "budget": tag(ship, lot.good) if tagged else None}
                  for lot in leg.lots if (lot.market or leg.buy) == market]
    return _sequence(ship, steps)


def _read(market: str) -> dict[str, Any]:
    return {"kind": "fetch_market", "system": system_of(market), "waypoint": market}


def sell_order(ship: str, leg: Leg) -> dict[str, Any]:
    """The way there and a fresh price: nothing is sold before it is seen."""
    return _sequence(ship, [_travel(ship, leg.sell, leg.via_sell), _read(leg.sell)])


def lot_order(ship: str, market: str, lots: dict[str, int], least: dict[str, float]) -> dict[str, Any]:
    """One transaction of each good (`lots`: units, at most its tradeVolume): a `sell_cargo` given its plan, which
    itself sells nothing under `least` at the price it reads before selling."""
    sell = {"kind": "sell_cargo", "ship": ship, "planned": True, "plan": dict.fromkeys(lots, market),
            "limit": lots, "min_price": {g: math.ceil(p) for g, p in least.items() if g in lots}, "burn": True}
    return _sequence(ship, [sell, _read(market)])
