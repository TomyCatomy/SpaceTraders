"""Choosing the cheapest source per type across systems, at the first listing (from the cache; no API call)."""
from typing import Any

from actors.buy_ships.costs import TripMap
from actors.buy_ships.deliver import order_targets
from actors.buy_ships.plan import remaining
from actors.buy_ships.signatures import offer_signature
from actors.buy_ships.sources import Sourcing, rank_yards
from actors.buy_ships.state import BuyShipsState
from actors.jump import known_links
from actors.prospect.opportunities import ship_prospects
from runtime.actor import StepContext
from runtime.leases import ship_lease

TOP = 3  # yards kept per type on the order (`sources`), for the view


def _see_cache(s: BuyShipsState, ctx: StepContext) -> None:
    """Once: the cache's jump links and every `then` entry's target; in `anywhere` mode, a yard per type."""
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "ship_prices") or s.targets is not None:
        return
    s.links = known_links(reader, reader.known_systems())
    s.targets = order_targets(s.then, s.deliver_to, ctx.supervisor, s.fleet)
    if s.anywhere:
        for ship_type, offer in reader.ship_specs().items():
            s.signatures.setdefault(ship_type, offer_signature(offer))
        _choose_all(s, reader, ctx)


def _choose_all(s: BuyShipsState, reader: Any, ctx: StepContext) -> None:
    """The best known yard of each type still to buy (none known: the system's shipyards decide, as before). The
    first to need a travelling presence ship names it, and later types rank with that ship."""
    leased = ctx.supervisor.leases.snapshot() if ctx.supervisor is not None else {}
    for ship_type in [t for t in remaining(s) if t not in s.yards]:
        ranked = rank_yards(_yards(s, reader, ctx, ship_type), _sourcing(s, reader, ship_type, leased))
        if not ranked:
            continue
        s.yards[ship_type], s.sources[ship_type] = ranked[0].shipyard, ranked[:TOP]
        if s.ship is None and ranked[0].presence is not None:
            s.ship, s.location = ranked[0].presence, s.fleet[ranked[0].presence].here()


def _yards(s: BuyShipsState, reader: Any, ctx: StepContext, ship_type: str) -> list:
    """Every yard with a known price of the type (prospects' `ship_prospects`, within `source_max_age`)."""
    found = ship_prospects(reader, ctx.clock.now(), ship_type=ship_type, max_age=s.source_max_age)
    return found[0].yards if found else []


def _sourcing(s: BuyShipsState, reader: Any, ship_type: str, leased: dict[str, list[str]]) -> Sourcing:
    spec = reader.ship_specs().get(ship_type)
    coords = {**s.coords, **{spot.waypoint: (spot.x, spot.y) for spot in s.fleet.values()}}
    trips = TripMap(reader, s.links, s.max_jumps, s.time_value, coords)
    docked = {spot.waypoint for symbol, spot in s.fleet.items() if spot.docked and symbol != s.ship}
    return Sourcing(trips=trips, candidates=_candidates(s, leased), docked=docked,
                    speed=spec.engine.speed if spec else 30, tank=spec.frame.fuelCapacity if spec else None,
                    target=(s.targets or [None])[0], delivery=s.delivery)


def _candidates(s: BuyShipsState, leased: dict[str, list[str]]) -> dict:
    """The presence ship if named, else every ship no other actor holds."""
    if s.ship is not None:
        return {s.ship: s.fleet[s.ship]} if s.ship in s.fleet else {}
    return {symbol: spot for symbol, spot in s.fleet.items()
            if not [h for h in leased.get(ship_lease(symbol), []) if h != s.actor_id]}
