"""
Suppliers: actors that get a good into a ship's hold at a pickup point, for a hauler (FulfillContract) to carry.

`SupplierState` is the interface. A supplier has a `good`, a `pickup` waypoint and a `ship`, and the caller sets
`units`: how many of the good the ship should hold when the supplier is done (as many as fit, if fewer). When it is
DONE the ship is at the pickup point, and `held`, `location`, `nav_status` and `cargo` report what it holds and where.
A supplier fails (permanently, with SupplyError, or after retries) when it cannot provide the good.

A supplier runs in one of two ways (FulfillContract decides from `ship`):
- **Own ship** (`ship` set by whoever builds it): the supplier works with its own ship, as a spawned actor running in
  parallel with the hauler. The hauler then meets the ship at the pickup point and the goods are transferred.
- **Hand-off** (`ship=None`): the hauler's own ship is handed to the supplier (`Call`ed with `ship` set to the
  hauler), so the supplier fills the hauler's hold directly. Natural for buyers: no second ship, no transfer.

`BuySupplier` (`BuySupplierState`, kind `buy_supply`): buy the good at the market at `pickup`.
1. Read the ship (fresh). On the first read, fix `target` = min(units, held + free room): what the ship will hold.
2. Travel to the pickup (`Call(TravelState(...))`, docked) and read the ship again (the trip may carry FUEL in the
   hold). Read the market there (fresh: prices are only shown while the ship is there).
3. Buy in transactions of at most `tradeVolume` until the ship holds `target` units (or the hold is full).

Crash safety: decisions come from the ship's cargo as last read and the fixed `target`, never from a counter. After a
failed or lost purchase reconcile re-reads the ship, so an applied purchase shows as cargo and is not bought again.
Fails permanently (SupplyError) when the good is not for sale at the pickup, costs more than `max_unit_price`, or
the hold is full of other goods before anything was bought.

`MineSupplier` (`MineSupplierState`, kind `mine_supply`): mine the good at the asteroid at `pickup`, with a ship that
has a mining laser.
1. Read the ship (fresh): its mounts (no laser: SupplyError), cargo and reactor cooldown. On the first read, fix
   `target` as above and `baseline`, the cargo of other goods it already carries (never jettisoned).
2. Travel to the pickup (`dock=False`), read the ship again, orbit if needed.
3. Extract once per cooldown (waited out with `busy_until`, no polling), with the cached survey of the pickup that
   has the highest share of the good (`CacheReader.best_survey`, if the context's cache has a reader and
   `use_surveys`). A survey the server rejects (`SURVEY_UNUSABLE_CODES`) is dropped from the cache and the next
   extraction goes without it (or with the next best). After each extraction, yields of other goods (anything above
   `baseline`, FUEL excepted) are jettisoned, one good per step, unless `jettison=False`; then the hold filling up
   with them ends the supplier early (with what it has, or SupplyError if that is nothing).
4. DONE in orbit at the pickup once the ship holds `target` units.

Crash safety as for BuySupplier: `target` and `baseline` are fixed, every decision comes from the cargo as last
read, and reconcile re-reads the ship (position, cargo, cooldown) after a failed or lost extraction, orbit or
jettison, so an extraction applied unseen shows as cargo and its cooldown is waited out.
"""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

import httpx

from actors.fetch import FetchMarketState, FetchShipState
from actors.travel import TravelState
from client.errors import SURVEY_UNUSABLE_CODES, error_code, is_permanent_error
from client.scheduler import Priority
from models.fleet.ship import Ship, ShipCargo, ShipCooldown
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, finished_sub


class SupplyError(Exception):
    """The supplier cannot provide the good. Permanent: retrying cannot help."""


class SupplierState(BaseState):
    """
    Base of every supplier state (subclasses declare `kind` and `phase`). What the caller sets: `good`, `pickup`,
    `ship` (an own-ship supplier) and `units`. What a DONE supplier reports: the rest.
    """
    good: str
    pickup: str  # where the goods are picked up: the ship ends here, holding them
    ship: str | None = None  # None: a hand-off supplier, given the hauler's ship when it runs
    units: int = 0  # how many of `good` the ship should hold when done (as many as fit, if fewer)

    # The ship, as last seen (when DONE: where the goods are and what the hold contains).
    held: int = 0  # units of `good` on board
    location: str | None = None  # while in transit: where it is going
    nav_status: str | None = None
    system: str | None = None
    cargo_capacity: int = 0
    cargo: dict[str, int] = {}

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)} if self.ship is not None else set()


def see_ship(s: SupplierState, ship: Ship) -> None:
    nav = ship.nav
    s.system, s.location, s.nav_status = nav.systemSymbol, nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    see_cargo(s, ship.cargo)


def see_cargo(s: SupplierState, cargo: ShipCargo) -> None:
    s.cargo_capacity = cargo.capacity
    s.cargo = {item.symbol: item.units for item in cargo.inventory}
    s.held = s.cargo.get(s.good, 0)


def free_room(s: SupplierState) -> int:
    return s.cargo_capacity - sum(s.cargo.values())


# --- BuySupplier ----------------------------------------------------------------------------------------------------

class BuyPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    MARKET = "MARKET"
    SAW_MARKET = "SAW_MARKET"
    BUY = "BUY"


class BuySupplierState(SupplierState):
    kind: Literal["buy_supply"] = "buy_supply"
    phase: BuyPhase = BuyPhase.SHIP

    max_unit_price: int | None = None  # refuse to buy above this purchase price

    target: int | None = None  # units of `good` to hold when done; fixed at the first read of the ship
    start_held: int | None = None  # units held at that first read
    # This visit to the market: valid while docked at the pickup, cleared on every read of the ship.
    price: int | None = None
    trade_volume: int | None = None

    # Bookkeeping for observability. Lost for a purchase that was applied but whose response a crash lost.
    bought: int = 0
    spent: int = 0


def _next(s: BuySupplierState) -> Outcome:
    done = s.held >= s.target or (free_room(s) <= 0 and s.held > s.start_held)  # the target, or as much as fits
    if not done and free_room(s) <= 0:
        raise SupplyError(f"{s.ship}'s hold is full of other goods ({s.cargo}); no room for {s.good}")
    if s.location != s.pickup or s.nav_status == "IN_TRANSIT" or not (done or s.nav_status == "DOCKED"):
        return Call(TravelState(ship=s.ship, dest=s.pickup, dock=True), then=BuyPhase.ARRIVED)
    if done:
        return None  # at the pickup point (docked, or in orbit if it already was there)
    if s.price is None:
        return BuyPhase.MARKET
    return BuyPhase.BUY


async def buy_fetch_ship(s: BuySupplierState, ctx: StepContext) -> Outcome:
    if s.ship is None:
        raise SupplyError(f"no ship to buy {s.good} with (a hand-off supplier runs with the hauler's ship)")
    return Call(FetchShipState(ship=s.ship), then=BuyPhase.SAW_SHIP)


async def buy_saw_ship(s: BuySupplierState, ctx: StepContext) -> Outcome:
    see_ship(s, finished_sub(s, FetchShipState).result)
    s.price = s.trade_volume = None
    if s.target is None:
        s.start_held = s.held
        s.target = max(s.held, min(s.units, s.held + free_room(s)))
    return _next(s)


async def buy_arrived(s: BuySupplierState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return BuyPhase.SHIP  # the trip may have left FUEL in the hold: count the room from a fresh read


async def buy_fetch_market(s: BuySupplierState, ctx: StepContext) -> Outcome:
    return Call(FetchMarketState(system=s.system, waypoint=s.pickup), then=BuyPhase.SAW_MARKET)


async def buy_saw_market(s: BuySupplierState, ctx: StepContext) -> Outcome:
    market = finished_sub(s, FetchMarketState).result
    trade = next((g for g in market.tradeGoods or [] if g.symbol == s.good and g.type != "IMPORT"), None)
    if trade is None:
        raise SupplyError(f"{s.good} is not for sale at {s.pickup}")
    if s.max_unit_price is not None and trade.purchasePrice > s.max_unit_price:
        raise SupplyError(f"{s.good} costs {trade.purchasePrice} at {s.pickup}, above the limit {s.max_unit_price}")
    s.price, s.trade_volume = trade.purchasePrice, trade.tradeVolume
    return _next(s)


async def buy_purchase(s: BuySupplierState, ctx: StepContext) -> Outcome:
    units = min(s.trade_volume, s.target - s.held, free_room(s))
    result = await ctx.api.fleet.purchase(s.ship, s.good, units)
    see_cargo(s, result.cargo)
    s.bought += result.transaction.units
    s.spent += result.transaction.totalPrice
    return _next(s)


class BuySupplier(Actor[BuySupplierState]):
    State = BuySupplierState
    steps = {
        BuyPhase.SHIP: buy_fetch_ship,
        BuyPhase.SAW_SHIP: buy_saw_ship,
        BuyPhase.ARRIVED: buy_arrived,
        BuyPhase.MARKET: buy_fetch_market,
        BuyPhase.SAW_MARKET: buy_saw_market,
        BuyPhase.BUY: buy_purchase,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, SupplyError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: BuySupplierState, ctx: StepContext) -> None:
        """A purchase may have been applied unseen: re-read the ship (`target` stays, so it is not bought twice)."""
        if s.sub is None and s.phase is BuyPhase.BUY:
            s.phase = BuyPhase.SHIP


# --- MineSupplier ---------------------------------------------------------------------------------------------------

def can_mine(mounts) -> bool:
    """Whether a ship with these mounts (models or symbols) has a mining laser."""
    return any((m if isinstance(m, str) else m.symbol).startswith("MOUNT_MINING_LASER") for m in mounts)


class MinePhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    ORBIT = "ORBIT"
    EXTRACT = "EXTRACT"
    JETTISON = "JETTISON"


class MineSupplierState(SupplierState):
    kind: Literal["mine_supply"] = "mine_supply"
    phase: MinePhase = MinePhase.SHIP

    use_surveys: bool = True  # extract with the best cached survey of the pickup for the good, when there is one
    jettison: bool = True  # throw away yields of other goods (else they stay and may fill the hold)

    target: int | None = None  # units of `good` to hold when done; fixed at the first read of the ship
    start_held: int | None = None
    baseline: dict[str, int] = {}  # other cargo at that first read: never jettisoned
    cooldown_until: datetime | None = None  # the reactor cooldown, server time

    # Bookkeeping for observability. Lost for an extraction whose response a crash lost.
    extractions: int = 0
    mined: int = 0  # units of `good` extracted
    jettisoned: int = 0
    last_survey: str | None = None  # signature of the survey of the last extraction, if any


def _junk(s: MineSupplierState) -> dict[str, int]:
    """Cargo the extractions added that is not the good (FUEL excepted: trips carry it): what to jettison."""
    junk = {g: n - s.baseline.get(g, 0) for g, n in s.cargo.items() if g not in (s.good, "FUEL")}
    return {g: n for g, n in sorted(junk.items()) if n > 0}


def _note_cooldown(s: MineSupplierState, cooldown: ShipCooldown, now: datetime) -> None:
    if cooldown.remainingSeconds <= 0:
        s.cooldown_until = None
    else:
        s.cooldown_until = cooldown.expiration or now + timedelta(seconds=cooldown.remainingSeconds)


def _mine_next(s: MineSupplierState) -> Outcome:
    if s.jettison and _junk(s):
        return MinePhase.JETTISON
    done = s.held >= s.target or (free_room(s) <= 0 and s.held > s.start_held)
    if not done and free_room(s) <= 0:
        raise SupplyError(f"{s.ship}'s hold is full of other goods ({s.cargo}); no room for {s.good}")
    if s.location != s.pickup or s.nav_status == "IN_TRANSIT":
        return Call(TravelState(ship=s.ship, dest=s.pickup, dock=False), then=MinePhase.ARRIVED)
    if done:
        return None
    if s.nav_status != "IN_ORBIT":
        return MinePhase.ORBIT
    return MinePhase.EXTRACT


async def mine_fetch_ship(s: MineSupplierState, ctx: StepContext) -> Outcome:
    if s.ship is None:
        raise SupplyError(f"no ship to mine {s.good} with (a hand-off supplier runs with the hauler's ship)")
    return Call(FetchShipState(ship=s.ship), then=MinePhase.SAW_SHIP)


async def mine_saw_ship(s: MineSupplierState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    if not can_mine(ship.mounts):
        raise SupplyError(f"{s.ship} has no mining laser")
    see_ship(s, ship)
    _note_cooldown(s, ship.cooldown, ctx.clock.now())
    if s.target is None:
        s.start_held = s.held
        s.target = max(s.held, min(s.units, s.held + free_room(s)))
        s.baseline = {g: n for g, n in s.cargo.items() if g != s.good}
    return _mine_next(s)


async def mine_arrived(s: MineSupplierState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return MinePhase.SHIP  # FUEL may be in the hold, and a refuel stop may have left it docked: read it


async def mine_orbit(s: MineSupplierState, ctx: StepContext) -> Outcome:
    s.nav_status = (await ctx.api.fleet.orbit(s.ship)).nav.status
    return _mine_next(s)


async def mine_extract(s: MineSupplierState, ctx: StepContext) -> Outcome:
    now = ctx.clock.now()
    if s.cooldown_until is not None and s.cooldown_until > now:
        s.busy_until = s.cooldown_until  # the runner sleeps (plus its margin), then this step runs again
        return MinePhase.EXTRACT
    reader = getattr(ctx.cache, "reader", None) if s.use_surveys else None
    view = reader.best_survey(s.pickup, s.good, now) if reader is not None and hasattr(reader, "best_survey") else None
    survey = None if view is None else view.survey
    try:
        result = await ctx.api.fleet.extract(s.ship, survey)
    except httpx.HTTPStatusError as error:
        if survey is None or error_code(error) not in SURVEY_UNUSABLE_CODES:
            raise
        drop = getattr(ctx.cache, "drop_survey", None)
        if drop is not None:
            drop(survey.signature)  # never offered again: the next extraction takes another or none
        return MinePhase.EXTRACT
    see_cargo(s, result.cargo)
    _note_cooldown(s, result.cooldown, ctx.clock.now())
    s.extractions += 1
    s.last_survey = None if survey is None else survey.signature
    if result.extraction.yield_.symbol == s.good:
        s.mined += result.extraction.yield_.units
    return _mine_next(s)


async def mine_jettison(s: MineSupplierState, ctx: StepContext) -> Outcome:
    good, units = next(iter(_junk(s).items()))
    result = await ctx.api.fleet.jettison(s.ship, good, units)
    see_cargo(s, result.cargo)
    s.jettisoned += units
    return _mine_next(s)


class MineSupplier(Actor[MineSupplierState]):
    State = MineSupplierState
    steps = {
        MinePhase.SHIP: mine_fetch_ship,
        MinePhase.SAW_SHIP: mine_saw_ship,
        MinePhase.ARRIVED: mine_arrived,
        MinePhase.ORBIT: mine_orbit,
        MinePhase.EXTRACT: mine_extract,
        MinePhase.JETTISON: mine_jettison,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, SupplyError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: MineSupplierState, ctx: StepContext) -> None:
        """After a failed or lost orbit, extraction or jettison: re-read the ship (cargo, position, cooldown)."""
        if s.sub is None and s.phase in (MinePhase.ORBIT, MinePhase.EXTRACT, MinePhase.JETTISON):
            s.phase = MinePhase.SHIP
