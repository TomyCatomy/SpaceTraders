"""Where probes can be bought now, and the shipyards a new system's first probe reads before anything else (pure).
A yard nobody has read a probe price at is never a source: nothing is ordered blind."""
from typing import Any

from actors.explore.buying import ANY_PRICE, supply_prices
from actors.explore.state import PROBE, ExploreState, ProbeRec, Step


def sources(s: ExploreState, reader: Any) -> dict[str, int]:
    """Claimed systems with a known probe price and one of ours in them (to buy, now or once it is free), without
    those a short order blocked."""
    here = {p.system for p in s.fleet.values() if p.step not in (Step.TRAVELLING, Step.LOST)}
    return {system: price for system, price in supply_prices(s, reader, ANY_PRICE).items()
            if system in here and system not in s.supply_blocked}


def unread_yards(reader: Any, system: str) -> list[str]:
    """The shipyards of `system` to read for a probe price: those selling probes or never read; none once a price is
    known there (or while its waypoints are not cached)."""
    known = reader.waypoints(system)
    if known is None or reader.ship_prices(PROBE, system=system):
        return []
    selling, read = set(reader.shipyards_selling(PROBE, system)), set(reader.shipyards(system))
    return sorted(w.symbol for w in known.value if any(t.symbol == "SHIPYARD" for t in w.traits or [])
                  and (w.symbol in selling or w.symbol not in read))


def beeline(s: ExploreState, reader: Any, p: ProbeRec) -> list[str]:
    """The yards `p`, the probe that stays in a system it has just reached, reads first (once a system)."""
    if p.role != "stay" or s.systems[p.system].yards_read:
        return []
    return unread_yards(reader, p.system)


def price_pending(s: ExploreState, reader: Any) -> set[str]:
    """Systems whose price is being read, or is about to be: what they need waits for it, as they may sell it."""
    found = {p.system for p in s.fleet.values() if p.pricing}
    return found | {p.system for p in s.fleet.values()
                    if p.step is Step.ARRIVED and p.child is None and not p.supply and beeline(s, reader, p)}
