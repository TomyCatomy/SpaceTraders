"""What BuyShips makes of a fleet listing and of a purchase."""
from actors.buy_ships.plan import count_types
from actors.buy_ships.signatures import ship_signature
from actors.buy_ships.state import Bought, BuyShipsError, BuyShipsState, Spot, system_of


def _see_fleet(s: BuyShipsState, ships: list) -> None:
    if s.before is None:
        s.before = sorted(ship.symbol for ship in ships)
    s.fleet = {ship.symbol: Spot.of(ship) for ship in ships}
    s.price = s.credits = None
    _note_lost_purchases(s)
    if s.ship is not None:
        _place_presence(s)


def _note_lost_purchases(s: BuyShipsState) -> None:
    """A ship that is new, ordered, and not in `bought`: a purchase whose response was lost."""
    seen = {b.symbol for b in s.bought} | set(s.before)
    for symbol, spot in sorted(s.fleet.items()):
        if symbol in seen:
            continue
        ship_type = next(iter(count_types({symbol: spot.signature}, s.signatures, s.known_types)), None)
        if ship_type in s.order:
            price = s.quotes.get(ship_type)
            s.bought.append(Bought(symbol=symbol, ship_type=ship_type, shipyard=spot.waypoint, price=price,
                                   estimated=True))
            s.spent += price or 0


def _place_presence(s: BuyShipsState) -> None:
    spot = s.fleet.get(s.ship)
    if spot is None:
        raise BuyShipsError(f"{s.ship} is not one of our ships")
    s.location = spot.here()  # None in transit: TravelTo waits for the arrival (and docks) before the shipyard is read
    s.system = s.system or (system_of(s.shipyard) if s.shipyard else spot.system)
    if spot.system != s.system and not s.allow_jump:
        raise BuyShipsError(f"{s.ship} is in {spot.system}, not in {s.system} (allow_jump lets it jump there)")


def _see_purchase(s: BuyShipsState, result) -> None:
    ship, transaction = result.ship, result.transaction
    s.known_types[ship.symbol] = transaction.shipType
    s.signatures.setdefault(transaction.shipType, ship_signature(ship))
    s.fleet[ship.symbol] = Spot.of(ship)
    s.bought.append(Bought(symbol=ship.symbol, ship_type=transaction.shipType, shipyard=s.location,
                           price=transaction.price))
    s.spent += transaction.price
    s.credits = result.agent.credits
    s.price = None  # it rose: read the shipyard again before the next purchase
