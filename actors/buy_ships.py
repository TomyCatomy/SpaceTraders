"""
BuyShips: buy new ships, e.g. `order={"SHIP_MINING_DRONE": 2, "SHIP_LIGHT_HAULER": 2}`.

Buying needs one of our ships at the shipyard (the "presence" ship; prices and specs are also only shown while one is
there). `ship` names it; without one the actor picks an unleased ship of the system itself (`PICK`: the one that
reaches the first shipyard soonest, satellites first on a tie) and claims it from then on. It always claims
`BUY_SHIPS_LEASE`, so only one BuyShips runs at a time (two would count each other's ships).

1. SHIPS: list every ship, fresh. The first listing records which ships existed before the order (`before`).
2. The system (default: the presence ship's, else the agent's headquarters'), its shipyards
   (`FetchWaypoints(traits=SHIPYARD)`) and what each sells (`FetchShipyard`, one per step), with STATIC_MAX_AGE.
   Known prices (`prices_seen`: those reads, and with a SqlFetchCache `CacheReader.ship_prices`, at most
   `price_max_age` old) choose the shipyard per type: the cheapest known, else the nearest to the presence ship.
3. Types are bought in the order's order (its priority when the money runs out): travel the presence ship there
   (`Call(TravelState)`), read the shipyard fresh (price, and the specs of every type it sells), read the agent's
   credits fresh, then buy ONE ship per step and read the shipyard again (the price rises with each purchase).
   A type is skipped (`skipped`, with the reason) when its next ship would leave less than `credit_reserve`, would
   push `spent` above `max_total_price`, or is not sold in the system / at the shipyard. The actor ends DONE when
   every type is bought or skipped.

Crash safety. A purchase is not idempotent, so how many ships are still needed is never taken from a counter but from
the fleet: `_owned` counts the ships of each ordered type among the ships listed (and returned by purchases) that are
not in `before` (with `fleet_target`: among all ships, so `order` is the fleet size wanted). A ship's type comes from
the purchase response when we saw it, else from its spec signature (frame, reactor, engine, mounts, modules) matched
against the specs the shipyard showed (`signatures`; a type is only bought after its shipyard was read with specs).
After a failed or interrupted purchase, reconcile goes back to SHIPS: the re-listing shows a ship the server sold us
unseen, so it is counted and not bought again (its price in `spent` is then the last quote, marked `estimated`).
Ships bought meanwhile by someone else (another process, a human) count too if they match.

After each purchase the cache's ship list snapshot is invalidated (`SqlFetchCache.invalidate_list(SHIPS_LIST_KEY)`)
and a running dispatcher actor is nudged, so it lists the fleet again and can put the new ships to work at once.

The `buy_ships` job (bottom) runs this with `fleet_target=True` on an idle ship of the dispatcher as presence ship.
"""
from collections import Counter
from datetime import timedelta
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel

from actors.fetch import FetchAgentState, FetchShipsState, FetchShipyardState, FetchWaypointsState
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.routing import distance, travel_seconds
from actors.travel import STATIC_MAX_AGE, TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.fleet.ship import Ship
from models.systems.shipyard import ShipyardShip
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.cache import SHIPS_LIST_KEY
from runtime.leases import ship_lease
from runtime.state import BaseState, finished_sub
from runtime.writeback import note_response, note_ship

BUY_SHIPS_LEASE = "buy_ships"  # held by every BuyShips actor: one order at a time
PRICE_MAX_AGE = timedelta(hours=1)  # cached ship prices younger than this count as known when choosing a shipyard


class BuyShipsError(Exception):
    """The order cannot go on (e.g. no ship to stand at the shipyard). Permanent."""


class BuyPhase(StrEnum):
    SHIPS = "SHIPS"
    SAW_SHIPS = "SAW_SHIPS"
    SAW_HQ = "SAW_HQ"
    SHIPYARDS = "SHIPYARDS"
    SAW_SHIPYARDS = "SAW_SHIPYARDS"
    YARDS = "YARDS"
    SAW_YARDS = "SAW_YARDS"
    PICK = "PICK"
    ARRIVED = "ARRIVED"
    YARD = "YARD"
    SAW_YARD = "SAW_YARD"
    CREDITS = "CREDITS"
    SAW_CREDITS = "SAW_CREDITS"
    BUY = "BUY"


class Spot(BaseModel):
    """One of our ships as last listed: where it is (or is going), how fast, and its spec signature."""
    system: str
    waypoint: str
    x: int
    y: int
    speed: int
    role: str
    signature: str

    @classmethod
    def of(cls, ship: Ship) -> "Spot":
        dest = ship.nav.route.destination  # where it is, or where it is going while in transit
        return cls(system=ship.nav.systemSymbol, waypoint=ship.nav.waypointSymbol, x=dest.x, y=dest.y,
                   speed=ship.engine.speed, role=ship.registration.role, signature=ship_signature(ship))


class Bought(BaseModel):
    symbol: str
    ship_type: str
    shipyard: str
    price: int | None = None
    estimated: bool = False  # the purchase response was lost: `price` is the last quote


class BuyShipsState(BaseState):
    kind: Literal["buy_ships"] = "buy_ships"
    phase: BuyPhase = BuyPhase.SHIPS

    order: dict[str, int]  # ship type -> how many to buy (with fleet_target: how many the fleet should have)
    fleet_target: bool = False
    system: str | None = None  # None: the presence ship's system, else the headquarters'
    ship: str | None = None  # the presence ship; None: pick an unleased ship of the system
    dock: bool = True  # dock the presence ship at the shipyard
    max_total_price: int | None = None  # spend at most this much on ships (this run)
    credit_reserve: int = 0  # never buy a ship that leaves fewer credits than this
    price_max_age: timedelta = PRICE_MAX_AGE

    # The fleet, as last listed (plus ships returned by purchases). `before`: the ships that existed at the start.
    before: list[str] | None = None
    fleet: dict[str, Spot] = {}
    known_types: dict[str, str] = {}  # ship symbol -> type, from purchase responses
    signatures: dict[str, str] = {}  # ship type -> spec signature, from shipyard reads with specs

    # The system's shipyards.
    shipyards: list[str] | None = None
    coords: dict[str, tuple[int, int]] = {}
    yard_cursor: int = 0
    yards_read: bool = False
    sells: dict[str, list[str]] = {}  # shipyard -> types it sells
    prices_seen: dict[str, dict[str, int]] = {}  # shipyard -> type -> price, recent enough to trust
    yards: dict[str, str] = {}  # type -> shipyard we buy it at; fixed once chosen

    # The presence ship's waypoint, and this visit's reads (cleared on every move and re-listing).
    location: str | None = None
    target_type: str | None = None  # the type `price` is for
    price: int | None = None
    credits: int | None = None
    quotes: dict[str, int] = {}  # type -> last price seen (for a purchase whose response was lost)

    # Bookkeeping.
    bought: list[Bought] = []
    spent: int = 0
    skipped: dict[str, str] = {}  # type -> why no (more) ships of it are bought

    def claims(self) -> set[str]:
        claims = {BUY_SHIPS_LEASE}
        if self.ship is not None:
            claims.add(ship_lease(self.ship))
        return claims


# --- pure helpers -------------------------------------------------------------------------------------------------

def _signature(frame: str, reactor: str, engine: str, mounts: list[str], modules: list[str]) -> str:
    return "|".join([frame, reactor, engine, ",".join(sorted(mounts)), ",".join(sorted(modules))])


def ship_signature(ship: Ship) -> str:
    """What a ship is built with; equal to `offer_signature` of the type it was bought as (until it is modified)."""
    return _signature(ship.frame.symbol, ship.reactor.symbol, ship.engine.symbol, [m.symbol for m in ship.mounts],
                      [m.symbol for m in ship.modules])


def offer_signature(offer: ShipyardShip) -> str:
    return _signature(offer.frame.symbol, offer.reactor.symbol, offer.engine.symbol,
                      [m.symbol for m in offer.mounts], [m.symbol for m in offer.modules])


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


def _next(s: BuyShipsState) -> Outcome:
    """What to do next, from the fleet as last seen and this visit's reads."""
    while True:
        rest = remaining(s)
        if not rest:
            return None
        if s.shipyards is None:
            return BuyPhase.SHIPYARDS
        if not s.yards_read:
            return BuyPhase.YARDS
        ship_type = next(iter(rest))
        yard = _choose_yard(s, ship_type)
        if yard is None:
            _skip(s, ship_type, f"not sold in {s.system}")
            continue
        if s.ship is None:
            return BuyPhase.PICK
        if s.location != yard:
            s.price = s.credits = None
            return Call(TravelState(ship=s.ship, dest=yard, dock=s.dock), then=BuyPhase.ARRIVED)
        if s.price is None or s.target_type != ship_type:
            s.target_type, s.price = ship_type, None
            return BuyPhase.YARD
        if s.credits is None:
            return BuyPhase.CREDITS
        if s.credits - s.price < s.credit_reserve:
            _skip(s, ship_type, f"costs {s.price}; the agent has {s.credits}, the reserve is {s.credit_reserve}")
            continue
        if s.max_total_price is not None and s.spent + s.price > s.max_total_price:
            _skip(s, ship_type, f"costs {s.price}; {s.spent} spent of max_total_price {s.max_total_price}")
            continue
        return BuyPhase.BUY


def _learn_offers(s: BuyShipsState, yard: str, offers: list[ShipyardShip]) -> None:
    for offer in offers:
        s.signatures[offer.type] = offer_signature(offer)
        s.prices_seen.setdefault(yard, {})[offer.type] = offer.purchasePrice
        s.quotes[offer.type] = offer.purchasePrice


def _learn_cached(s: BuyShipsState, ctx: StepContext) -> None:
    """Known prices and specs from the cache (filled by any ship that read a shipyard), if there is one."""
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "ship_prices"):
        return
    for ship_type, offer in reader.ship_specs(s.system).items():
        s.signatures.setdefault(ship_type, offer_signature(offer))
    since = ctx.clock.now() - s.price_max_age
    for ship_type in s.order:
        for price in reader.ship_prices(ship_type, system=s.system, since=since):
            if ship_type in s.sells.get(price.shipyard, []):
                s.prices_seen.setdefault(price.shipyard, {}).setdefault(ship_type, price.purchase_price)


def _after_purchase(ctx: StepContext) -> None:
    """The fleet changed: drop the cache's ship list and wake a running dispatcher to list it again."""
    invalidate = getattr(ctx.cache, "invalidate_list", None)
    if invalidate is not None:
        invalidate(SHIPS_LIST_KEY)
    supervisor = ctx.supervisor
    if supervisor is not None:
        for state in supervisor.snapshot():
            if state.get("kind") == "dispatcher":
                supervisor.nudge(state["actor_id"])


# --- steps --------------------------------------------------------------------------------------------------------

async def fetch_ships(s: BuyShipsState, ctx: StepContext) -> Outcome:
    return Call(FetchShipsState(), then=BuyPhase.SAW_SHIPS)


async def saw_ships(s: BuyShipsState, ctx: StepContext) -> Outcome:
    ships = finished_sub(s, FetchShipsState).result
    if s.before is None:
        s.before = sorted(ship.symbol for ship in ships)
    s.fleet = {ship.symbol: Spot.of(ship) for ship in ships}
    s.price = s.credits = None
    # A ship that is new, ordered, and not in `bought`: a purchase whose response was lost.
    seen = {b.symbol for b in s.bought}
    before = set(s.before)
    for symbol, spot in sorted(s.fleet.items()):
        if symbol in before or symbol in seen:
            continue
        types = count_types({symbol: spot.signature}, s.signatures, s.known_types)
        ship_type = next(iter(types), None)
        if ship_type in s.order:
            price = s.quotes.get(ship_type)
            s.bought.append(Bought(symbol=symbol, ship_type=ship_type, shipyard=spot.waypoint, price=price,
                                   estimated=True))
            s.spent += price or 0
    if s.ship is not None:
        spot = s.fleet.get(s.ship)
        if spot is None:
            raise BuyShipsError(f"{s.ship} is not one of our ships")
        s.location = spot.waypoint
        if s.system is None:
            s.system = spot.system
        if spot.system != s.system:
            raise BuyShipsError(f"{s.ship} is in {spot.system}, not in {s.system}")
    if s.system is None:
        return Call(FetchAgentState(max_age=STATIC_MAX_AGE), then=BuyPhase.SAW_HQ)
    return _next(s)


async def saw_hq(s: BuyShipsState, ctx: StepContext) -> Outcome:
    s.system = finished_sub(s, FetchAgentState).result.headquarters.rsplit("-", 1)[0]
    return _next(s)


async def fetch_shipyards(s: BuyShipsState, ctx: StepContext) -> Outcome:
    order = FetchWaypointsState(system=s.system, traits="SHIPYARD", max_age=STATIC_MAX_AGE)
    return Call(order, then=BuyPhase.SAW_SHIPYARDS)


async def saw_shipyards(s: BuyShipsState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    s.shipyards = sorted(w.symbol for w in waypoints)
    s.coords.update({w.symbol: (w.x, w.y) for w in waypoints})
    s.coords.update({spot.waypoint: (spot.x, spot.y) for spot in s.fleet.values()})
    s.yard_cursor = 0
    s.yards_read = not s.shipyards
    return _next(s)


async def fetch_yards(s: BuyShipsState, ctx: StepContext) -> Outcome:
    order = FetchShipyardState(system=s.system, waypoint=s.shipyards[s.yard_cursor], max_age=STATIC_MAX_AGE)
    return Call(order, then=BuyPhase.SAW_YARDS)


async def saw_yards(s: BuyShipsState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchShipyardState)
    s.sells[fetched.waypoint] = sorted(t.type for t in fetched.result.shipTypes)
    if fetched.result.ships and ctx.clock.now() - fetched.fetched_at <= s.price_max_age:
        _learn_offers(s, fetched.waypoint, fetched.result.ships)
    s.yard_cursor += 1
    if s.yard_cursor < len(s.shipyards):
        return BuyPhase.YARDS
    s.yards_read = True
    _learn_cached(s, ctx)
    return _next(s)


async def pick(s: BuyShipsState, ctx: StepContext) -> Outcome:
    leased = ctx.supervisor.leases.snapshot() if ctx.supervisor is not None else {}
    ship = pick_presence(s, s.yards[next(iter(remaining(s)))], leased)
    if ship is None:
        raise BuyShipsError(f"no unleased ship in {s.system} to stand at the shipyard")
    s.ship, s.location = ship, s.fleet[ship].waypoint
    return _next(s)  # the Call of TravelTo leases the ship before it makes any request


async def arrived(s: BuyShipsState, ctx: StepContext) -> Outcome:
    s.location = finished_sub(s, TravelState).dest
    return _next(s)


async def fetch_yard(s: BuyShipsState, ctx: StepContext) -> Outcome:
    # Fresh: prices and specs, now that the presence ship is there.
    return Call(FetchShipyardState(system=s.system, waypoint=s.location), then=BuyPhase.SAW_YARD)


async def saw_yard(s: BuyShipsState, ctx: StepContext) -> Outcome:
    shipyard = finished_sub(s, FetchShipyardState).result
    if shipyard.ships is None:
        raise BuyShipsError(f"{s.location} shows no prices: {s.ship} is not there")
    _learn_offers(s, s.location, shipyard.ships)
    offer = next((o for o in shipyard.ships if o.type == s.target_type), None)
    if offer is None:
        _skip(s, s.target_type, f"not for sale at {s.location}")
    else:
        s.price = offer.purchasePrice
    return _next(s)


async def fetch_credits(s: BuyShipsState, ctx: StepContext) -> Outcome:
    return Call(FetchAgentState(), then=BuyPhase.SAW_CREDITS)


async def saw_credits(s: BuyShipsState, ctx: StepContext) -> Outcome:
    s.credits = finished_sub(s, FetchAgentState).result.credits
    return _next(s)


async def buy(s: BuyShipsState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.purchase_ship(s.target_type, s.location)
    note_ship(ctx, result.ship)  # the new ship, whole
    note_response(ctx, None, result)  # the agent's credits
    ship, transaction = result.ship, result.transaction
    s.known_types[ship.symbol] = transaction.shipType
    s.signatures.setdefault(transaction.shipType, ship_signature(ship))
    s.fleet[ship.symbol] = Spot.of(ship)
    s.bought.append(Bought(symbol=ship.symbol, ship_type=transaction.shipType, shipyard=s.location,
                           price=transaction.price))
    s.spent += transaction.price
    s.credits = result.agent.credits
    s.price = None  # it rose: read the shipyard again before the next purchase
    _after_purchase(ctx)
    return _next(s)


class BuyShips(Actor[BuyShipsState]):
    State = BuyShipsState
    steps = {
        BuyPhase.SHIPS: fetch_ships,
        BuyPhase.SAW_SHIPS: saw_ships,
        BuyPhase.SAW_HQ: saw_hq,
        BuyPhase.SHIPYARDS: fetch_shipyards,
        BuyPhase.SAW_SHIPYARDS: saw_shipyards,
        BuyPhase.YARDS: fetch_yards,
        BuyPhase.SAW_YARDS: saw_yards,
        BuyPhase.PICK: pick,
        BuyPhase.ARRIVED: arrived,
        BuyPhase.YARD: fetch_yard,
        BuyPhase.SAW_YARD: saw_yard,
        BuyPhase.CREDITS: fetch_credits,
        BuyPhase.SAW_CREDITS: saw_credits,
        BuyPhase.BUY: buy,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, BuyShipsError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: BuyShipsState, ctx: StepContext) -> None:
        """
        Only BUY changes the game. After it failed or was interrupted the server may have sold us the ship unseen:
        start over from SHIPS, whose fresh listing shows it (and `_next` then buys only what is still missing).
        A finished sub-actor waiting to be consumed, and the read-only phases, need nothing.
        """
        if s.sub is None and s.phase is BuyPhase.BUY:
            s.phase = BuyPhase.SHIPS


# --- the `buy_ships` job (actors/jobs.py) ---------------------------------------------------------------------------

def missing_ships(order: dict[str, int], fleet: list[Ship], signatures: dict[str, str]) -> dict[str, int]:
    """Ships of each type the fleet lacks to have `order[type]` of each (types recognised by `signatures`)."""
    owned = count_types({ship.symbol: ship_signature(ship) for ship in fleet}, signatures)
    return {t: n - owned[t] for t, n in order.items() if n > owned[t]}


def buy_ships_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> BuyShipsState | None:
    """
    Use this ship as the presence ship to grow the fleet to `params["order"]` (ship type -> how many the fleet should
    have, counting ships already owned). Other params (optional): `system` (default: the ship's), `max_total_price`
    (per run), `credit_reserve`. Restrict the rule to suitable ships (e.g. `frames: ["FRAME_PROBE"]`).

    Declines when another BuyShips runs (its lease), without a cache, when the cache has no complete ship list (the
    dispatcher's scan fills it), when the ship is in another system, when the cached fleet already has the order
    (types recognised by the specs of cached shipyard reads), when no shipyard the cache knows sells a missing type,
    or when the cached credits minus the reserve pay for none of the missing types at their known price.
    """
    order = {t: int(n) for t, n in (params.get("order") or {}).items()}
    system = params.get("system") or ship.system
    reader = context.reader
    if (not order or BUY_SHIPS_LEASE in context.leases or ship.system != system or reader is None
            or not hasattr(reader, "ship_specs")):
        return None
    fleet = reader.fleet()
    if fleet is None:
        return None
    specs = reader.ship_specs(system)
    missing = missing_ships(order, fleet.value, {t: offer_signature(o) for t, o in specs.items()})
    if reader.shipyards(system):  # the cache knows the system's shipyards: only types sold there
        missing = {t: n for t, n in missing.items() if reader.shipyards_selling(t, system)}
    if not missing:
        return None
    reserve = int(params.get("credit_reserve", 0))
    agent = reader.agent()
    if agent is not None:
        def affordable(t: str) -> bool:
            prices = reader.ship_prices(t, system=system)
            return not prices or agent.value.credits - prices[0].purchase_price >= reserve
        if not any(affordable(t) for t in missing):
            return None
    return BuyShipsState(ship=ship.symbol, order=order, fleet_target=True, system=system,
                         max_total_price=params.get("max_total_price"), credit_reserve=reserve)


JOBS.register("buy_ships", buy_ships_job,
              "grow the fleet to params.order (ship type -> count), using this ship at the shipyard "
              "(params: order, system, max_total_price, credit_reserve)", wants_context=True)
