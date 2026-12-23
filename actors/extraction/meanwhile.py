"""A transport site with a market next to it: its extractors sell there while no transport is at hand."""
from datetime import timedelta
from typing import Any

from actors.extraction.presence import due_within
from actors.extraction.rates import rate_of
from actors.extraction.sell_here import NoSaleMarket, resolve_sell_at
from actors.extraction.site import TRANSPORT, SiteSpec
from actors.extraction.state import ExtractionState
from runtime.actor import StepContext


def find_market(reader: Any, s: ExtractionState, site: SiteSpec, found: list[str], now: Any) -> None:
    """A transport site next to markets that take all of its yield anyone buys keeps them as `sell_at`."""
    if site.sale != TRANSPORT or site.sell_at or site.goods or not found:
        return
    try:
        markets = resolve_sell_at(reader, s.system, site.waypoint, site.mode, now, found)
    except NoSaleMarket:
        return
    traded = {good: set(reader.markets_trading(good, system=s.system)) for good in found}
    if all(at & set(markets) for at in traded.values() if at):  # a good no market buys is jettisoned anyway
        site.sell_at = markets


def sells_meanwhile(s: ExtractionState, ctx: StepContext, site: SiteSpec, ship: str, found: list[str],
               here: dict[str, float], hauled: dict[str, float]) -> bool:
    """No transport at the site or due before `ship`'s hold fills, and a market next to it for everything."""
    if site.sale != TRANSPORT or not site.sell_at or site.goods or not found or any(
            g in hauled and g not in here for g in found):
        return False
    room = s.capacity.get(ship, 0) - sum(s.carried.get(ship, {}).values())
    rate = rate_of(s.rates, ship)
    fills = timedelta(seconds=max(0, room) / rate) if rate > 0 else timedelta()
    absent = not due_within(s, ctx, site.waypoint, fills)
    s.sale_view[site.waypoint]["meanwhile"] = absent
    return absent
