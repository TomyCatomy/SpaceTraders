"""When and how many probes to buy (pure over the cache): the price limit, what the credit floor allows."""
from typing import Any

from actors.buy_ships import BuyShipsState
from actors.explore.graph import open_neighbours, slots
from actors.explore.state import OUTLIER_FACTOR, PROBE, ExploreState, ProbeRec
from runtime.state import HandHold


def price_limit(s: ExploreState, reader: Any) -> int:
    """The most one probe may cost: `max_probe_price`, and under OUTLIER_FACTOR times the cheapest known probe
    price (a yard asking several times the usual is not a normal price)."""
    known = [p.purchase_price for p in reader.ship_prices(PROBE)]
    return min(s.max_probe_price, int(min(known) * OUTLIER_FACTOR)) if known else s.max_probe_price


def estimate(s: ExploreState, reader: Any, system: str, limit: int) -> int | None:
    """What a probe costs in `system`: the cheapest cached price there; 0 where none is known (the purchase itself
    checks the real price against the limit and the credit floor); None when the cache says it is over the limit."""
    known = [p.purchase_price for p in reader.ship_prices(PROBE, system=system)]
    price = min(known) if known else 0
    return price if price <= limit else None


def has_yard(reader: Any, system: str) -> bool:
    """Whether `system` may have a shipyard (its cached waypoints show one, or are not cached)."""
    known = reader.waypoints(system)
    return known is None or any(t.symbol == "SHIPYARD" for w in known.value for t in w.traits or [])


def affordable(s: ExploreState, price: int) -> int:
    """How many probes at `price` the credit floor lets Explore buy (all of them when the credits are not known)."""
    return 10 ** 6 if s.credits is None else max(0, (s.credits - s.credit_reserve) // max(1, price))


def supply_prices(s: ExploreState, reader: Any, limit: int) -> dict[str, int]:
    """Claimed systems that sell probes at a normal price (cached), with that price."""
    found = {system: estimate(s, reader, system, limit) for system, rec in s.systems.items() if rec.reached
             and reader.ship_prices(PROBE, system=system)}
    return {system: price for system, price in found.items() if price is not None}


def arrival_count(s: ExploreState, p: ProbeRec) -> int:
    """Probes to buy in the system `p` arrived at: `probes_per_system`, else one per unclaimed neighbour; capped."""
    wanted = p.supply or (s.probes_per_system if s.probes_per_system is not None else open_neighbours(s, p.system))
    return min(wanted, s.max_probes, slots(s))


def order_for(s: ExploreState, reader: Any, p: ProbeRec) -> BuyShipsState | None:
    """The purchase order `p` makes where it is, or None: no shipyard, an outlier price, or the credit floor."""
    limit = price_limit(s, reader)
    price = estimate(s, reader, p.system, limit) if has_yard(reader, p.system) else None
    count = 0 if price is None else min(arrival_count(s, p), affordable(s, price))
    if count <= 0:
        return None
    return BuyShipsState(order={PROBE: count}, ship=p.ship, system=p.system, credit_reserve=s.credit_reserve,
                         max_unit_price=limit, then=HandHold(hold=True) if s.handover else None)
