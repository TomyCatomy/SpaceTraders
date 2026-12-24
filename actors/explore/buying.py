"""When and how many probes to buy (pure over the cache): the price limit, what the credit floor allows."""
from typing import Any

from actors.buy_ships import BuyShipsState
from actors.explore.graph import frontier, slots
from actors.explore.needs import available, free_onward, shortfall
from actors.explore.source import destinations, plan
from actors.explore.state import OUTLIER_FACTOR, PROBE, ExploreState, ProbeRec, Step
from runtime.state import HandHold

ANY_PRICE = 10 ** 9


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
    """How many probes at `price` the credits let Explore buy (all of them when the credits are not known)."""
    return 10 ** 6 if s.credits is None else max(0, s.credits // max(1, price))


def supply_prices(s: ExploreState, reader: Any, limit: int) -> dict[str, int]:
    """Claimed systems that sell probes at a normal price (cached), with that price."""
    found = {system: estimate(s, reader, system, limit) for system, rec in s.systems.items() if rec.reached
             and reader.ship_prices(PROBE, system=system)}
    return {system: price for system, price in found.items() if price is not None}


def wanted_now(s: ExploreState, need: dict[str, int], buyer: str | None = None) -> int:
    """Probes that systems lack (claimable ones and those short of their need) that no free probe can serve
    (the `buyer`, which stays where it is, does not count as one)."""
    stays = s.fleet.get(buyer)
    free = available(s, need) - (stays is not None and free_onward(s, stays, need))
    return max(0, len(frontier(s)) + sum(shortfall(s, need).values()) - free)


def arrival_count(s: ExploreState, p: ProbeRec, need: dict[str, int]) -> int:
    """Probes to buy in the system `p` arrived at: its `supply`, else `probes_per_system`, else all that are wanted
    now; under `max_probes` if one is set."""
    if p.supply:
        wanted = p.supply
    elif s.probes_per_system is not None:
        wanted = s.probes_per_system
    else:
        wanted = wanted_now(s, need, p.ship)
    wanted = min(wanted, slots(s) + sum(shortfall(s, need).values()))
    return wanted if s.max_probes is None else min(wanted, s.max_probes)


def yard_prices(s: ExploreState, reader: Any) -> dict[str, int]:
    """Claimed systems a probe can be bought in (at any price), with one of ours free to buy it."""
    buyers = {p.system for p in s.fleet.values() if p.step is Step.SETTLED}
    return {system: price for system, price in supply_prices(s, reader, ANY_PRICE).items()
            if system in buyers and system not in s.supply_blocked}


def _expensive(s: ExploreState, reader: Any, p: ProbeRec, need: dict[str, int]) -> tuple[list[str], int | None]:
    """Where the yard at hand is over the limit: the places it is still the cheapest source for, and the cap."""
    wanted = arrival_count(s, p, need)
    local = min(q.purchase_price for q in reader.ship_prices(PROBE, system=p.system))
    dests = destinations(s, need)[-wanted:] if wanted > 0 else []
    return plan(s, reader, dests, yard_prices(s, reader) | {p.system: local}).get(p.system, ([], None))


def order_for(s: ExploreState, reader: Any, p: ProbeRec, need: dict[str, int] | None = None) -> BuyShipsState | None:
    """The purchase order `p` makes where it is, or None: no shipyard, a dearer source than elsewhere, or too few
    credits. A supply order pays up to its own cap (the next cheapest source); an arrival one up to `price_limit`,
    over it only where this yard is still the cheapest to import from."""
    if not has_yard(reader, p.system):
        return None
    limit: int | None = p.supply_cap if p.supply else price_limit(s, reader)
    price = estimate(s, reader, p.system, ANY_PRICE if limit is None or p.supply else limit)
    if price is None:
        dests, limit = _expensive(s, reader, p, need or {})
        count, p.supply_for = len(dests), dests
        price = min(q.purchase_price for q in reader.ship_prices(PROBE, system=p.system))
    else:
        count = arrival_count(s, p, need or {})
    count = min(count, affordable(s, price))
    p.supply_for = p.supply_for[:max(0, count)]
    if count <= 0:
        return None
    then = HandHold(hold=True) if s.handover else None
    return BuyShipsState(order={PROBE: count}, ship=p.ship, system=p.system, local=True, max_unit_price=limit,
                         then=then)
