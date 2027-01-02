"""What to buy and where: what the fleet still lacks, the shipyard and the presence ship."""
from collections import Counter
from typing import Callable

from actors.buy_ships.state import BuyShipsState, Spot
from actors.routing import distance, travel_seconds
from runtime.leases import ship_lease


def count_types(signatures_by_ship: dict[str, str], signatures: dict[str, str],
                known_types: dict[str, str] | None = None) -> Counter:
    """How many ships of each type: by known type, else by spec signature (the first matching type)."""
    by_signature: dict[str, str] = {}
    for ship_type, signature in signatures.items():
        by_signature.setdefault(signature, ship_type)
    counts: Counter = Counter()
    for symbol, signature in signatures_by_ship.items():
        ship_type = (known_types or {}).get(symbol) or by_signature.get(signature)
        if ship_type is not None:
            counts[ship_type] += 1
    return counts


def _owned(s: BuyShipsState) -> Counter:
    """Ships of each type that count toward the order: new since the start, or all with `fleet_target`."""
    before = set(s.before or [])
    ships = {sym: spot.signature for sym, spot in s.fleet.items() if (s.fleet_target or sym not in before)
             and (not s.local or spot.system == s.system)}
    return count_types(ships, s.signatures, s.known_types)


def remaining(s: BuyShipsState) -> dict[str, int]:
    """Ships still to buy per type, in the order's order, without skipped types."""
    owned = _owned(s)
    return {t: n - owned[t] for t, n in s.order.items() if n > owned[t] and t not in s.skipped}


def _skip(s: BuyShipsState, ship_type: str, reason: str) -> None:
    s.skipped[ship_type] = reason
    s.price = None


def _choose_yard(s: BuyShipsState, ship_type: str) -> str | None:
    """The shipyard to buy `ship_type` at: the cheapest known price, then the nearest; fixed once chosen."""
    if ship_type in s.yards:
        return s.yards[ship_type]
    candidates = sorted(y for y in s.shipyards or [] if ship_type in s.sells.get(y, []))
    if not candidates:
        return None
    priced = [y for y in candidates if ship_type in s.prices_seen.get(y, {})]
    dist = _distance_from(s)
    key = (lambda y: (s.prices_seen[y][ship_type], dist(y), y)) if priced else (lambda y: (dist(y), y))
    s.yards[ship_type] = min(priced or candidates, key=key)
    return s.yards[ship_type]


def _distance_from(s: BuyShipsState) -> Callable[[str], float]:
    """Distance from the presence ship's location (0 when either end's coordinates are unknown)."""
    here = s.coords.get(s.location) if s.location else None
    return lambda y: 0.0 if here is None or y not in s.coords else distance(here, s.coords[y])


def pick_presence(s: BuyShipsState, yard: str, leased: dict[str, list[str]]) -> str | None:
    """The unleased ship of the system that reaches `yard` soonest (satellites first on a tie), or None."""
    free = [(symbol, spot) for symbol, spot in sorted(s.fleet.items())
            if spot.system == s.system and not [h for h in leased.get(ship_lease(symbol), []) if h != s.actor_id]]
    if not free:
        return None
    target = s.coords.get(yard)
    return min(free, key=lambda item: (_seconds_to(item[1], yard, target), item[1].role != "SATELLITE", item[0]))[0]


def _seconds_to(spot: Spot, yard: str, target: tuple[int, int] | None) -> int:
    if spot.waypoint == yard or target is None:
        return 0
    return travel_seconds(distance((spot.x, spot.y), target), max(1, spot.speed))
