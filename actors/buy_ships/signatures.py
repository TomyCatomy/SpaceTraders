"""A ship's signature: what makes two ships the same type for an order."""
from models.fleet.ship import Ship
from models.systems.shipyard import ShipyardShip


def _signature(frame: str, reactor: str, engine: str, mounts: list[str], modules: list[str]) -> str:
    return "|".join([frame, reactor, engine, ",".join(sorted(mounts)), ",".join(sorted(modules))])


def ship_signature(ship: Ship) -> str:
    """What a ship is built with; equal to `offer_signature` of the type it was bought as (until it is modified)."""
    return _signature(ship.frame.symbol, ship.reactor.symbol, ship.engine.symbol, [m.symbol for m in ship.mounts],
                      [m.symbol for m in ship.modules])


def offer_signature(offer: ShipyardShip) -> str:
    return _signature(offer.frame.symbol, offer.reactor.symbol, offer.engine.symbol,
                      [m.symbol for m in offer.mounts], [m.symbol for m in offer.modules])
