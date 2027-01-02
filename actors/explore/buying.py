"""The probe price limit, how many are wanted, and the order a buying probe places (pure over the cache)."""
from typing import Any

from actors.buy_ships import BuyShipsState
from actors.explore.graph import frontier
from actors.explore.needs import available, free_onward, shortfall
from actors.explore.state import OUTLIER_FACTOR, PROBE, ExploreState, ProbeRec
from runtime.state import HandHold

ANY_PRICE = 10 ** 9


def price_limit(s: ExploreState, reader: Any) -> int:
    """The most one probe may cost: `max_probe_price`, and under OUTLIER_FACTOR times the cheapest known probe
    price (a yard asking several times the usual is not a normal price)."""
    known = [p.purchase_price for p in reader.ship_prices(PROBE)]
    return min(s.max_probe_price, int(min(known) * OUTLIER_FACTOR)) if known else s.max_probe_price


def affordable(credits: int | None, price: int) -> int:
    """How many probes at `price` `credits` buy (all of them when the credits are not known)."""
    return 10 ** 6 if credits is None else max(0, credits // max(1, price))


def supply_prices(s: ExploreState, reader: Any, limit: int) -> dict[str, int]:
    """Claimed systems that sell probes at a normal price (cached), with that price."""
    found: dict[str, int] = {}
    for system, rec in s.systems.items():
        known = [p.purchase_price for p in reader.ship_prices(PROBE, system=system)] if rec.reached else []
        if known and min(known) <= limit:
            found[system] = min(known)
    return found


def wanted_now(s: ExploreState, need: dict[str, int], buyer: str | None = None) -> int:
    """Probes that systems lack (claimable ones and those short of their need) that no free probe can serve
    (the `buyer`, which stays where it is, does not count as one)."""
    stays = s.fleet.get(buyer)
    free = available(s, need) - (stays is not None and free_onward(s, stays, need))
    return max(0, len(frontier(s)) + sum(shortfall(s, need).values()) - free)


def order_for(s: ExploreState, p: ProbeRec) -> BuyShipsState | None:
    """The purchase order `p` makes where it is (`purchases.assign` chose how many and up to what price)."""
    if p.supply <= 0:
        return None
    then = HandHold(hold=True) if s.handover else None
    return BuyShipsState(order={PROBE: p.supply}, ship=p.ship, system=p.system, local=True,
                         max_unit_price=p.supply_cap, then=then)
