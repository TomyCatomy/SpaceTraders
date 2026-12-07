"""What to buy and where: what the fleet still lacks, the shipyard and the presence ship."""
from collections import Counter

from actors.buy_ships.state import BuyShipsState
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
    ships = {sym: spot.signature for sym, spot in s.fleet.items() if s.fleet_target or sym not in before}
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
    here = s.coords.get(s.location) if s.location else None

    def dist(y: str) -> float:
        return 0.0 if here is None or y not in s.coords else distance(here, s.coords[y])

    priced = [y for y in candidates if ship_type in s.prices_seen.get(y, {})]
    if priced:
        yard = min(priced, key=lambda y: (s.prices_seen[y][ship_type], dist(y), y))
    else:
        yard = min(candidates, key=lambda y: (dist(y), y))
    s.yards[ship_type] = yard
    return yard


def pick_presence(s: BuyShipsState, yard: str, leased: dict[str, list[str]]) -> str | None:
    """The unleased ship of the system that reaches `yard` soonest (satellites first on a tie), or None."""
    target = s.coords.get(yard)
    best = None
    for symbol, spot in sorted(s.fleet.items()):
        holders = [h for h in leased.get(ship_lease(symbol), []) if h != s.actor_id]
        if spot.system != s.system or holders:
            continue
        seconds = 0 if spot.waypoint == yard or target is None else travel_seconds(
            distance((spot.x, spot.y), target), max(1, spot.speed))
        key = (seconds, spot.role != "SATELLITE", symbol)
        if best is None or key < best[0]:
            best = (key, symbol)
    return None if best is None else best[1]
