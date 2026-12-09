"""What the markets next to a site buy, how old the prices behind a site's values are, and its one-line summary."""
from datetime import datetime
from typing import Any

from actors.extraction import SiteRank
from actors.prospect.opportunities.models import DroneOffer, SpotGood, SpotMarket

_LISTS = ("exports", "imports", "exchange")


def spot_goods(view: Any, prices: list, goods: list[str]) -> list[SpotGood]:
    """The goods of `goods` (all, if empty) a market lists, with its last known sell price and trade volume."""
    listed = set() if view is None else {i.symbol for f in _LISTS for i in getattr(view.market, f)}
    priced = {p.good: p for p in prices if view is not None and p.market == view.market.symbol}
    wanted = sorted(g for g in listed | set(priced) if not goods or g in goods)
    return [SpotGood(good=g, sell_price=priced[g].sell_price if g in priced else None,
                     trade_volume=priced[g].trade_volume if g in priced else None,
                     prices_at=priced[g].prices_at if g in priced else None) for g in wanted]


def oldest_price(prices: list, values: dict[str, float], spots: list[SpotMarket]) -> datetime | None:
    """The oldest of: each valued good's best known sale price in the system, and the spot markets' prices."""
    times = [max((p for p in prices if p.good == good), key=lambda p: p.sell_price).prices_at
             for good in values if any(p.good == good for p in prices)]
    times += [g.prices_at for s in spots for g in s.goods if g.prices_at is not None]
    return min(times, default=None)


def describe_site(r: SiteRank, spots: list[SpotMarket], best: float | None, drone: DroneOffer | None) -> str:
    worth = ("value unknown (no valid survey)" if r.value_per_unit is None
             else f"{r.value_per_unit} per unit hauled" + (f", {round(best)}/h per drone" if best else ""))
    text = f"{r.mode} at {r.waypoint} ({r.type}): {worth}"
    if spots:
        text += f"; market {'here' if spots[0].distance == 0 else 'nearby'}: {spots[0].market}"
    if drone is not None and drone.price is not None:
        text += f"; drone {drone.price} at {drone.shipyard}"
    return text
