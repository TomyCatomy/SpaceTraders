"""
Mining a PROCUREMENT contract: X miner ships extract the contract's good at one asteroid and stay there; Y hauler
ships shuttle it to the delivery waypoint. Three actors:

- `MineContract` (`MineContractState`, kind `mine_contract`): the coordinator. Reads the ships and the contract,
  picks the mining waypoint (given; else the best one the cached surveys show for the good, `waypoint_yield`; else
  `pick_waypoint` from the deposit traits), accepts the contract, then spawns one `ContractMiner` per miner and one
  `ContractHauler` per hauler with `Spawn(wait="any")`. A child that fails is restarted after a backoff (like
  ScoutMarkets); the others keep working. When a hauler finishes DONE (it delivered the term's last units), the
  coordinator asks every other child to stop (`request_stop`, applied between their steps), re-reads the contract,
  starts on the next open term if there is one, else fulfills.
- `ContractMiner` (`MinerState`, kind `contract_miner`), one ship: travel to the waypoint once (orbit), then loop:
  jettison goods nobody wants (anything but the good and `keep`), hand the good to a hauler in orbit at the
  waypoint, survey if it has a surveyor and no valid survey with the good is cached, extract (with the best cached
  survey for the good, if any) once the reactor cooldown is over. With a full hold and no hauler it waits for a
  hauler's nudge (or `poll`). Runs until asked to stop.
- `ContractHauler` (`HaulerState`, kind `contract_hauler`), one ship: fly to the waypoint, orbit, take transfers
  until the hold is full, or holds what the term still needs (less what the other haulers carry), or has waited
  `max_wait` with something aboard; fly to the destination (docked), deliver, fly back. DONE once the term is
  complete.

**Hand-over.** Miners push: a miner reads every ship (`FetchShips`, fresh: one request shows both holds and where the
haulers are) and transfers `min(its units, the hauler's free room)` to the hauler with the most room that is in
orbit at the waypoint. The API requires the same waypoint and the same nav status (both docked or both in orbit; 4271)
and room in the receiving hold (4217); a transfer refused for the receiver's position or hold (`TRANSFER_TARGET_CODES`)
is not a failure: the miner looks again after its next extraction. A miner nudges the receiving hauler after each
transfer and a hauler nudges the miners when it starts loading (`Supervisor.nudge`, in memory, only to save waiting;
a nudge lost to a restart costs nothing: a reloaded waiting actor looks at once, see `awaiting_nudge`).

**Crash safety.** Every decision comes from the holds and positions last read, never from counts of what was done:
after a failed or interrupted direct request (orbit, jettison, transfer, survey, extract, deliver), reconcile sends the
actor back to SHIP, which re-reads its ship (and the hauler the contract). A transfer whose response was lost shows up
as less cargo on the miner (and more on the hauler at the next listing), so the rest is transferred, never the whole
batch again; a delivery shows up as `unitsFulfilled`. Cooldowns are waited out with `busy_until` from the ship's
`cooldown` (re-read after a restart), so no request hits a cooldown. `extracted` / `transferred` / `delivered` are
bookkeeping only. Surveys are never stored on the state: the miner keeps a signature and loads the survey from the
cache; one refused as unusable (`SURVEY_UNUSABLE_CODES`, or of another waypoint) is dropped from the cache and the
next best one is used.

**Leftovers.** Miners keep mining until the coordinator stops them, so up to a hold per miner (and what a hauler
could not deliver) is left over; it stays aboard for the next contract or a sale. Goods other than the contract's
are jettisoned at once (except `keep`, default FUEL): selling them would need a hauler trip to a market that buys
them, which this first version does not plan.
"""
import asyncio
import functools
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from actors.fetch import (
    FetchContractsState,
    FetchContractState,
    FetchMarketState,
    FetchShipsState,
    FetchShipState,
    FetchWaypointsState,
)
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.scout import restart_backoff
from actors.survey import can_survey, pick_waypoint
from actors.travel import STATIC_MAX_AGE, TravelState
from client.errors import (
    SURVEY_UNUSABLE_CODES,
    SURVEY_WRONG_WAYPOINT,
    TRANSFER_TARGET_CODES,
    error_code,
    is_permanent_error,
)
from client.scheduler import Priority
from models.contracts.contract import Contract, ContractOrder
from models.fleet.ship import Mount, Ship, ShipCargo, ShipCooldown
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.cache import system_of
from runtime.leases import contract_lease, ship_lease
from runtime.state import BaseState, Status, finished_sub, newly_finished_children, running_children
from runtime.writeback import note_cargo, note_response, note_ship

DEFAULT_POLL = timedelta(minutes=2)  # a waiting miner / hauler looks again this often without a nudge
DEFAULT_MAX_WAIT = timedelta(minutes=15)  # a hauler with something aboard leaves the mine after waiting this long
SURVEY_MARGIN = timedelta(seconds=30)  # a survey used for extracting must stay valid at least this much longer
SURVEY_MISS_EXTRACTIONS = 3  # after a survey without the good, extract this often before surveying again
DEFAULT_KEEP = ("FUEL",)  # goods a miner never jettisons besides the contract's


class MiningError(Exception):
    """A mining order that cannot work (no mining laser, no hold, another system, no usable contract). Permanent."""


def can_mine(mounts: list[Mount] | list[str]) -> bool:
    """Whether a ship with these mounts (models or symbols) has a mining laser."""
    return any((m if isinstance(m, str) else m.symbol).startswith("MOUNT_MINING_LASER") for m in mounts)


def _where(ship: Ship) -> str:
    nav = ship.nav
    return nav.route.destination.symbol if nav.status == "IN_TRANSIT" else nav.waypointSymbol


def _holds(cargo: ShipCargo) -> dict[str, int]:
    return {item.symbol: item.units for item in cargo.inventory}


def _cooldown_end(cooldown: ShipCooldown | None, now: datetime) -> datetime | None:
    if cooldown is None or cooldown.remainingSeconds <= 0:
        return None
    return cooldown.expiration or now + timedelta(seconds=cooldown.remainingSeconds)


def _nudge(ctx: StepContext, kind: str, ships: list[str], parent_id: str | None) -> None:
    """Wake the running siblings of `kind` commanding `ships` (spawned by the same coordinator). In memory only."""
    if ctx.supervisor is None:
        return
    for state in ctx.supervisor.running():
        if state.kind == kind and getattr(state, "ship", None) in ships and state.parent_id == parent_id:
            ctx.supervisor.nudge(state.actor_id)


def request_stop(state: BaseState) -> None:
    """
    A `Supervisor.update` change: ask a running miner or hauler to finish (DONE) before its next own step. A sub-actor
    in progress (a trip, a read) completes first. No-op on finished or other states.
    """
    if state.finished or not isinstance(state, (MinerState, HaulerState)):
        return
    state.stop_requested = True
    if state.sub is None:
        state.busy_until = None
        state.awaiting_nudge = False


def _stoppable(step):
    """Step decorator: finish instead, once a stop was requested."""
    @functools.wraps(step)
    async def wrapper(s, ctx: StepContext) -> Outcome:
        if s.stop_requested:
            return None
        return await step(s, ctx)
    return wrapper


# --- the miner ---------------------------------------------------------------------------------------------------

class MinerPhase(StrEnum):
    SHIP = "SHIP"  # fetch the ship
    SAW_SHIP = "SAW_SHIP"
    TRAVEL = "TRAVEL"  # fly to the waypoint (once)
    ARRIVED = "ARRIVED"
    ORBIT = "ORBIT"
    JETTISON = "JETTISON"  # one unwanted good per step
    HAULERS = "HAULERS"  # read every ship: where the haulers are, how much room they have
    SAW_HAULERS = "SAW_HAULERS"
    TRANSFER = "TRANSFER"  # hand the good to the chosen hauler
    SURVEY = "SURVEY"
    EXTRACT = "EXTRACT"  # wait out the cooldown, choose a survey
    EXTRACT_PLAIN = "EXTRACT_PLAIN"
    EXTRACT_SURVEY = "EXTRACT_SURVEY"
    WAIT = "WAIT"  # hold full, no hauler: until a nudge or `poll`, then look for haulers again


MINER_DIRECT = frozenset({MinerPhase.ORBIT, MinerPhase.JETTISON, MinerPhase.TRANSFER, MinerPhase.SURVEY,
                          MinerPhase.EXTRACT, MinerPhase.EXTRACT_PLAIN, MinerPhase.EXTRACT_SURVEY, MinerPhase.WAIT})


class MinerState(BaseState):
    kind: Literal["contract_miner"] = "contract_miner"
    phase: MinerPhase = MinerPhase.SHIP

    ship: str
    waypoint: str  # where it mines
    good: str  # what it keeps and hands to the haulers
    haulers: list[str] = []  # ships it may transfer to
    keep: list[str] = list(DEFAULT_KEEP)  # other goods it does not jettison
    survey: bool = True  # with a surveyor mount and a cache: survey when no valid survey with the good is cached
    poll: timedelta = DEFAULT_POLL
    stop_requested: bool = False

    # The ship, as last seen.
    system: str | None = None
    position: str | None = None  # where it is, or where it is flying to
    nav_status: str | None = None
    capacity: int = 0
    cargo: dict[str, int] = {}
    cooldown_until: datetime | None = None  # server time
    can_survey: bool = False

    # Decisions.
    look: bool = True  # look for a hauler before the next extraction (set when the hold gained the good)
    target: str | None = None  # the hauler chosen to receive, and its free room as read
    target_room: int = 0
    survey_signature: str | None = None  # the survey chosen for the next extraction (loaded from the cache)
    survey_after: int = 0  # survey again only once `extractions` reaches this (after a survey without the good)

    # Bookkeeping (a request whose response was lost is not counted).
    extractions: int = 0
    extracted: int = 0  # units of the good
    jettisoned: dict[str, int] = {}
    transferred: int = 0
    surveys_made: int = 0
    surveys_dropped: int = 0
    last_yield: str | None = None

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}


def _miner_free(s: MinerState) -> int:
    return s.capacity - sum(s.cargo.values())


def _junk(s: MinerState) -> list[str]:
    return sorted(g for g in s.cargo if g != s.good and g not in s.keep)


def _see_miner(s: MinerState, ship: Ship, now: datetime) -> None:
    s.system, s.position, s.nav_status = ship.nav.systemSymbol, _where(ship), ship.nav.status
    s.capacity, s.cargo = ship.cargo.capacity, _holds(ship.cargo)
    s.cooldown_until = _cooldown_end(ship.cooldown, now)
    s.can_survey = can_survey(ship.mounts)


def _reader(ctx: StepContext) -> Any:
    reader = getattr(ctx.cache, "reader", None)
    return reader if reader is not None and hasattr(reader, "best_survey") else None


def _wants_survey(s: MinerState, ctx: StepContext, now: datetime) -> bool:
    if not (s.survey and s.can_survey and s.extractions >= s.survey_after):
        return False
    reader = _reader(ctx)
    if reader is None or getattr(ctx.cache, "store_surveys", None) is None:
        return False  # nowhere to keep surveys
    return reader.best_survey(s.waypoint, s.good, now + SURVEY_MARGIN) is None


def _miner_next(s: MinerState, ctx: StepContext) -> Outcome:
    """What to do next, from the ship as last seen."""
    if s.stop_requested:
        return None
    if s.position != s.waypoint or s.nav_status == "IN_TRANSIT":
        return MinerPhase.TRAVEL
    if s.nav_status != "IN_ORBIT":
        return MinerPhase.ORBIT
    if _junk(s):
        return MinerPhase.JETTISON
    if s.look and s.cargo.get(s.good, 0) > 0 and s.haulers:
        return MinerPhase.HAULERS
    if _miner_free(s) > 0:
        return MinerPhase.SURVEY if _wants_survey(s, ctx, ctx.clock.now()) else MinerPhase.EXTRACT
    s.busy_until = ctx.clock.now() + s.poll  # full: wait for a hauler's nudge, or look again after `poll`
    s.awaiting_nudge = True
    return MinerPhase.WAIT


async def miner_fetch_ship(s: MinerState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=MinerPhase.SAW_SHIP)


@_stoppable
async def miner_saw_ship(s: MinerState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    if not can_mine(ship.mounts):
        raise MiningError(f"{s.ship} has no mining laser")
    if ship.cargo.capacity <= 0:
        raise MiningError(f"{s.ship} has no cargo hold")
    if system_of(s.waypoint) != ship.nav.systemSymbol:
        raise MiningError(f"{s.waypoint} is not in {ship.nav.systemSymbol}, where {s.ship} is")
    _see_miner(s, ship, ctx.clock.now())
    s.look = True
    return _miner_next(s, ctx)


@_stoppable
async def miner_travel(s: MinerState, ctx: StepContext) -> Outcome:
    return Call(TravelState(ship=s.ship, dest=s.waypoint, dock=False, use_cargo_fuel=False),
                then=MinerPhase.ARRIVED)


@_stoppable
async def miner_arrived(s: MinerState, ctx: StepContext) -> Outcome:
    trip = finished_sub(s, TravelState)
    s.position, s.nav_status = s.waypoint, trip.nav_status
    return _miner_next(s, ctx)


@_stoppable
async def miner_orbit(s: MinerState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.orbit(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status = result.nav.status
    return _miner_next(s, ctx)


@_stoppable
async def miner_jettison(s: MinerState, ctx: StepContext) -> Outcome:
    good = _junk(s)[0]
    units = s.cargo[good]
    result = await ctx.api.fleet.jettison(s.ship, good, units)
    note_response(ctx, s.ship, result)
    s.cargo = _holds(result.cargo)
    s.jettisoned[good] = s.jettisoned.get(good, 0) + units
    return _miner_next(s, ctx)


@_stoppable
async def miner_haulers(s: MinerState, ctx: StepContext) -> Outcome:
    return Call(FetchShipsState(), then=MinerPhase.SAW_HAULERS)


@_stoppable
async def miner_saw_haulers(s: MinerState, ctx: StepContext) -> Outcome:
    ships = {ship.symbol: ship for ship in finished_sub(s, FetchShipsState).result}
    if s.ship in ships:
        _see_miner(s, ships[s.ship], ctx.clock.now())  # the same snapshot as the haulers'
    rooms = {}
    for symbol in s.haulers:
        hauler = ships.get(symbol)
        if hauler is None or _where(hauler) != s.waypoint or hauler.nav.status != s.nav_status:
            continue
        room = hauler.cargo.capacity - hauler.cargo.units
        if room > 0:
            rooms[symbol] = room
    if rooms and s.cargo.get(s.good, 0) > 0 and s.nav_status == "IN_ORBIT":
        s.target = max(sorted(rooms), key=lambda h: rooms[h])
        s.target_room = rooms[s.target]
        return MinerPhase.TRANSFER
    s.look, s.target = False, None  # look again after the next extraction (or a wait)
    return _miner_next(s, ctx)


@_stoppable
async def miner_transfer(s: MinerState, ctx: StepContext) -> Outcome:
    units = min(s.cargo.get(s.good, 0), s.target_room)
    target = s.target
    s.target, s.target_room = None, 0
    if units <= 0 or target is None:
        s.look = False
        return _miner_next(s, ctx)
    try:
        result = await ctx.api.fleet.transfer(s.ship, s.good, units, target)
    except Exception as error:
        if error_code(error) not in TRANSFER_TARGET_CODES:
            raise
        s.look = False  # the hauler left, or has less room than read: look again after the next extraction
        return _miner_next(s, ctx)
    note_response(ctx, s.ship, result)
    note_cargo(ctx, target, result.targetCargo)
    s.cargo = _holds(result.cargo)
    s.transferred += units
    s.look = s.cargo.get(s.good, 0) > 0  # still holding some: another hauler may have room
    _nudge(ctx, "contract_hauler", [target], s.parent_id)
    return _miner_next(s, ctx)


@_stoppable
async def miner_survey(s: MinerState, ctx: StepContext) -> Outcome:
    now = ctx.clock.now()
    if s.cooldown_until is not None and s.cooldown_until > now:
        s.busy_until = s.cooldown_until
        return MinerPhase.SURVEY
    result = await ctx.api.fleet.create_survey(s.ship)
    note_response(ctx, s.ship, result)
    now = ctx.clock.now()
    store = getattr(ctx.cache, "store_surveys", None)
    if store is not None:
        store(result.surveys, now)
    s.surveys_made += 1
    if not any(survey.share(s.good) > 0 for survey in result.surveys):
        s.survey_after = s.extractions + SURVEY_MISS_EXTRACTIONS
    s.cooldown_until = _cooldown_end(result.cooldown, now)
    return _miner_next(s, ctx)


@_stoppable
async def miner_extract(s: MinerState, ctx: StepContext) -> Outcome:
    """Wait out the cooldown, then choose how to extract: with the best valid cached survey for the good, if any."""
    now = ctx.clock.now()
    if s.cooldown_until is not None and s.cooldown_until > now:
        s.busy_until = s.cooldown_until
        return MinerPhase.EXTRACT
    reader = _reader(ctx)
    best = None if reader is None else reader.best_survey(s.waypoint, s.good, now + SURVEY_MARGIN)
    s.survey_signature = None if best is None else best.signature
    return MinerPhase.EXTRACT_PLAIN if best is None else MinerPhase.EXTRACT_SURVEY


def _extracted(s: MinerState, ctx: StepContext, result: Any) -> Outcome:
    now = ctx.clock.now()
    note_response(ctx, s.ship, result)
    got = result.extraction.yield_
    s.cargo = _holds(result.cargo)
    s.cooldown_until = _cooldown_end(result.cooldown, now)
    s.extractions += 1
    if got.symbol == s.good:
        s.extracted += got.units
        s.look = True
    s.last_yield = f"{got.units} {got.symbol}" + (f" (survey {s.survey_signature})" if s.survey_signature else "")
    s.survey_signature = None
    return _miner_next(s, ctx)


@_stoppable
async def miner_extract_plain(s: MinerState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.extract(s.ship)
    return _extracted(s, ctx, result)


@_stoppable
async def miner_extract_survey(s: MinerState, ctx: StepContext) -> Outcome:
    reader = _reader(ctx)
    view = None if reader is None or s.survey_signature is None else reader.survey(s.survey_signature)
    if view is None or view.expiration <= ctx.clock.now():
        return MinerPhase.EXTRACT  # gone from the cache meanwhile: choose again
    try:
        result = await ctx.api.fleet.extract_with_survey(s.ship, view.survey)
    except Exception as error:
        if error_code(error) not in SURVEY_UNUSABLE_CODES | {SURVEY_WRONG_WAYPOINT}:
            raise
        drop = getattr(ctx.cache, "drop_survey", None)
        if drop is not None:
            drop(s.survey_signature)
        s.surveys_dropped += 1
        s.survey_signature = None
        return MinerPhase.EXTRACT  # the next best survey, or none
    return _extracted(s, ctx, result)


@_stoppable
async def miner_wait(s: MinerState, ctx: StepContext) -> Outcome:
    s.look = True  # nudged by a hauler, or `poll` passed
    return _miner_next(s, ctx)


class ContractMiner(Actor[MinerState]):
    State = MinerState
    steps = {
        MinerPhase.SHIP: miner_fetch_ship,
        MinerPhase.SAW_SHIP: miner_saw_ship,
        MinerPhase.TRAVEL: miner_travel,
        MinerPhase.ARRIVED: miner_arrived,
        MinerPhase.ORBIT: miner_orbit,
        MinerPhase.JETTISON: miner_jettison,
        MinerPhase.HAULERS: miner_haulers,
        MinerPhase.SAW_HAULERS: miner_saw_haulers,
        MinerPhase.TRANSFER: miner_transfer,
        MinerPhase.SURVEY: miner_survey,
        MinerPhase.EXTRACT: miner_extract,
        MinerPhase.EXTRACT_PLAIN: miner_extract_plain,
        MinerPhase.EXTRACT_SURVEY: miner_extract_survey,
        MinerPhase.WAIT: miner_wait,
    }
    priority = Priority.INCOME

    @staticmethod
    async def reconcile(s: MinerState, ctx: StepContext) -> None:
        """After a direct request (or a wait) that may have been applied unseen: re-read the ship (SHIP)."""
        if s.sub is None and s.phase in MINER_DIRECT:
            s.phase = MinerPhase.SHIP

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, MiningError) or is_permanent_error(error)


# --- the hauler --------------------------------------------------------------------------------------------------

class HaulerPhase(StrEnum):
    SHIP = "SHIP"  # fetch the ship
    SAW_SHIP = "SAW_SHIP"
    CONTRACT = "CONTRACT"  # fetch the contract (how much the term still needs)
    SAW_CONTRACT = "SAW_CONTRACT"
    TRAVEL_MINE = "TRAVEL_MINE"
    TRAVEL_DEST = "TRAVEL_DEST"
    ARRIVED = "ARRIVED"
    ORBIT = "ORBIT"
    WAIT = "WAIT"  # loading: until a nudge or a timer, then read the ships
    LOAD = "LOAD"
    SAW_LOAD = "SAW_LOAD"
    DELIVER = "DELIVER"
    MARKET = "MARKET"  # selling (no contract): read the market at the destination (trade volume)
    SAW_MARKET = "SAW_MARKET"
    SELL = "SELL"


HAULER_DIRECT = frozenset({HaulerPhase.ORBIT, HaulerPhase.WAIT, HaulerPhase.DELIVER, HaulerPhase.SELL})


class HaulerState(BaseState):
    kind: Literal["contract_hauler"] = "contract_hauler"
    phase: HaulerPhase = HaulerPhase.SHIP

    ship: str
    waypoint: str  # the mine
    contract_id: str | None  # None: sell the good at `destination` instead, until `quota` units are sold
    good: str
    destination: str  # the term's delivery waypoint, or the market it sells at
    quota: int = 0  # selling: units to sell before finishing
    haulers: list[str] = []  # every hauler of the job (this one included): what the others carry counts
    miners: list[str] = []  # nudged when this hauler starts loading
    max_wait: timedelta = DEFAULT_MAX_WAIT
    poll: timedelta = DEFAULT_POLL
    stop_requested: bool = False

    # The ship, as last seen.
    position: str | None = None
    nav_status: str | None = None
    capacity: int = 0
    cargo: dict[str, int] = {}

    # The term, as last seen.
    need: int | None = None  # units still to deliver
    others_held: int = 0  # units of the good the other haulers carry (they deliver them)
    loading_since: datetime | None = None  # when it started waiting at the mine (with the timeout, survives restarts)

    # Selling: this visit's market read (cleared on every trip).
    trade_volume: int | None = None
    price: int | None = None

    # Bookkeeping. `sold` also decides when a seller is done (a lost sale is counted by reconcile, from the hold).
    trips: int = 0
    delivered: int = 0
    sold: int = 0
    earned: int = 0

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}


def _term(contract: Contract, good: str, destination: str) -> ContractOrder | None:
    return next((t for t in contract.terms.deliver or []
                 if t.tradeSymbol == good and t.destinationSymbol == destination), None)


def _see_hauler(s: HaulerState, ship: Ship) -> None:
    s.position, s.nav_status = _where(ship), ship.nav.status
    s.capacity, s.cargo = ship.cargo.capacity, _holds(ship.cargo)


def _see_term(s: HaulerState, contract: Contract) -> None:
    term = _term(contract, s.good, s.destination)
    s.need = 0 if term is None or contract.fulfilled else term.unitsRequired - term.unitsFulfilled


def _hauler_next(s: HaulerState, ctx: StepContext) -> Outcome:
    if s.stop_requested or (s.need is not None and s.need <= 0):
        return None
    now = ctx.clock.now()
    held = s.cargo.get(s.good, 0)
    free = s.capacity - sum(s.cargo.values())
    if held > 0 and s.position == s.destination and s.nav_status == "DOCKED":  # whatever made it come: unload
        if s.contract_id is not None:
            return HaulerPhase.DELIVER
        return HaulerPhase.MARKET if s.trade_volume is None else HaulerPhase.SELL
    timed_out = s.loading_since is not None and now >= s.loading_since + s.max_wait
    if held > 0 and (held >= s.need - s.others_held or free <= 0 or timed_out):
        return HaulerPhase.TRAVEL_DEST
    if free <= 0:
        raise MiningError(f"{s.ship}'s hold is full of other goods ({s.cargo})")
    if s.position != s.waypoint or s.nav_status == "IN_TRANSIT":
        return HaulerPhase.TRAVEL_MINE
    if s.nav_status != "IN_ORBIT":
        return HaulerPhase.ORBIT
    if s.loading_since is None:
        s.loading_since = now
        _nudge(ctx, "contract_miner", s.miners, s.parent_id)
    s.busy_until = now + s.poll
    if held > 0:
        s.busy_until = min(s.busy_until, s.loading_since + s.max_wait)
    s.awaiting_nudge = True
    return HaulerPhase.WAIT


async def hauler_fetch_ship(s: HaulerState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=HaulerPhase.SAW_SHIP)


@_stoppable
async def hauler_saw_ship(s: HaulerState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    if ship.cargo.capacity <= 0:
        raise MiningError(f"{s.ship} has no cargo hold")
    _see_hauler(s, ship)
    return HaulerPhase.CONTRACT


@_stoppable
async def hauler_fetch_contract(s: HaulerState, ctx: StepContext) -> Outcome:
    if s.contract_id is None:  # selling
        s.need = s.quota - s.sold
        return _hauler_next(s, ctx)
    return Call(FetchContractState(contract_id=s.contract_id), then=HaulerPhase.SAW_CONTRACT)


@_stoppable
async def hauler_saw_contract(s: HaulerState, ctx: StepContext) -> Outcome:
    _see_term(s, finished_sub(s, FetchContractState).result)
    return _hauler_next(s, ctx)


@_stoppable
async def hauler_travel_mine(s: HaulerState, ctx: StepContext) -> Outcome:
    return Call(TravelState(ship=s.ship, dest=s.waypoint, dock=False, use_cargo_fuel=False),
                then=HaulerPhase.ARRIVED)


@_stoppable
async def hauler_travel_dest(s: HaulerState, ctx: StepContext) -> Outcome:
    s.loading_since = s.trade_volume = s.price = None
    return Call(TravelState(ship=s.ship, dest=s.destination, dock=True, use_cargo_fuel=False),
                then=HaulerPhase.ARRIVED)


@_stoppable
async def hauler_arrived(s: HaulerState, ctx: StepContext) -> Outcome:
    trip = finished_sub(s, TravelState)
    s.position, s.nav_status = trip.dest, trip.nav_status
    if trip.dest == s.waypoint:
        return HaulerPhase.CONTRACT  # other haulers may have delivered meanwhile
    return _hauler_next(s, ctx)


@_stoppable
async def hauler_orbit(s: HaulerState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.orbit(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status = result.nav.status
    return _hauler_next(s, ctx)


@_stoppable
async def hauler_wait(s: HaulerState, ctx: StepContext) -> Outcome:
    return HaulerPhase.LOAD  # nudged by a miner's transfer, or a timer passed


@_stoppable
async def hauler_load(s: HaulerState, ctx: StepContext) -> Outcome:
    return Call(FetchShipsState(), then=HaulerPhase.SAW_LOAD)


@_stoppable
async def hauler_saw_load(s: HaulerState, ctx: StepContext) -> Outcome:
    ships = {ship.symbol: ship for ship in finished_sub(s, FetchShipsState).result}
    if s.ship in ships:
        _see_hauler(s, ships[s.ship])
    s.others_held = sum(_holds(ships[h].cargo).get(s.good, 0) for h in s.haulers if h != s.ship and h in ships)
    return _hauler_next(s, ctx)


@_stoppable
async def hauler_deliver(s: HaulerState, ctx: StepContext) -> Outcome:
    units = min(s.cargo.get(s.good, 0), s.need)
    result = await ctx.api.contracts.deliver(s.contract_id, s.ship, s.good, units)
    note_response(ctx, s.ship, result)
    _see_term(s, result.contract)
    s.cargo = _holds(result.cargo)
    s.delivered += units
    s.trips += 1
    return _hauler_next(s, ctx)


@_stoppable
async def hauler_market(s: HaulerState, ctx: StepContext) -> Outcome:
    return Call(FetchMarketState(system=system_of(s.destination), waypoint=s.destination),
                then=HaulerPhase.SAW_MARKET)


@_stoppable
async def hauler_saw_market(s: HaulerState, ctx: StepContext) -> Outcome:
    market = finished_sub(s, FetchMarketState).result
    trade = next((g for g in market.tradeGoods or [] if g.symbol == s.good), None)
    if trade is None:
        raise MiningError(f"{s.destination} does not trade {s.good}")
    s.trade_volume, s.price = trade.tradeVolume, trade.sellPrice
    return _hauler_next(s, ctx)


@_stoppable
async def hauler_sell(s: HaulerState, ctx: StepContext) -> Outcome:
    units = min(s.cargo.get(s.good, 0), s.trade_volume)
    result = await ctx.api.fleet.sell(s.ship, s.good, units)
    note_response(ctx, s.ship, result)
    s.cargo = _holds(result.cargo)
    s.sold += result.transaction.units
    s.earned += result.transaction.totalPrice
    s.need = s.quota - s.sold
    if s.cargo.get(s.good, 0) > 0:
        return HaulerPhase.SELL  # sell the rest of the load (at most `tradeVolume` units per sale)
    s.trips += 1
    s.trade_volume = None
    return _hauler_next(s, ctx)


class ContractHauler(Actor[HaulerState]):
    State = HaulerState
    steps = {
        HaulerPhase.SHIP: hauler_fetch_ship,
        HaulerPhase.SAW_SHIP: hauler_saw_ship,
        HaulerPhase.CONTRACT: hauler_fetch_contract,
        HaulerPhase.SAW_CONTRACT: hauler_saw_contract,
        HaulerPhase.TRAVEL_MINE: hauler_travel_mine,
        HaulerPhase.TRAVEL_DEST: hauler_travel_dest,
        HaulerPhase.ARRIVED: hauler_arrived,
        HaulerPhase.ORBIT: hauler_orbit,
        HaulerPhase.WAIT: hauler_wait,
        HaulerPhase.LOAD: hauler_load,
        HaulerPhase.SAW_LOAD: hauler_saw_load,
        HaulerPhase.DELIVER: hauler_deliver,
        HaulerPhase.MARKET: hauler_market,
        HaulerPhase.SAW_MARKET: hauler_saw_market,
        HaulerPhase.SELL: hauler_sell,
    }
    priority = Priority.INCOME

    @staticmethod
    async def reconcile(s: HaulerState, ctx: StepContext) -> None:
        """
        After a direct request (or a wait) that may have been applied unseen: re-read the ship and the term (SHIP).
        After a sale, re-read the ship here (one GET): the hold it held before the sale, less what it holds now, was
        sold (the hauler alone commands the ship), so `sold`, which ends the run, counts a sale whose response was lost.
        """
        if s.sub is not None or s.phase not in HAULER_DIRECT:
            return
        if s.phase is not HaulerPhase.SELL:
            s.phase = HaulerPhase.SHIP
            return
        ship = await ctx.api.fleet.get_ship(s.ship)
        note_ship(ctx, ship)
        before = s.cargo.get(s.good, 0)
        _see_hauler(s, ship)
        s.sold += max(0, before - s.cargo.get(s.good, 0))
        s.trade_volume = None  # read the market again
        s.phase = HaulerPhase.CONTRACT

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, MiningError) or is_permanent_error(error)


# --- the coordinator ---------------------------------------------------------------------------------------------

class MinePhase(StrEnum):
    SHIPS = "SHIPS"  # read every ship
    SAW_SHIPS = "SAW_SHIPS"  # check them; read the contract(s)
    SAW_CONTRACT = "SAW_CONTRACT"
    SAW_CONTRACTS = "SAW_CONTRACTS"
    WAYPOINTS = "WAYPOINTS"  # read the waypoints, to pick the mine from the traits
    PICK = "PICK"
    ACCEPT = "ACCEPT"
    SPAWN = "SPAWN"  # start the miners and haulers
    COLLECT = "COLLECT"  # a child finished or a restart is due; stop the others once the term is delivered
    CHECK = "CHECK"  # every child has finished: read the contract again
    SAW_CHECK = "SAW_CHECK"
    FULFILL = "FULFILL"


SPAWNED = frozenset({MinePhase.COLLECT})


class MineContractState(BaseState):
    kind: Literal["mine_contract"] = "mine_contract"
    phase: MinePhase = MinePhase.SHIPS

    miners: list[str]
    haulers: list[str]
    contract_id: str | None = None  # None: the first usable PROCUREMENT contract (accepted ones first)
    # Without a contract: mine `sell` and sell it at the market `sell_at` until `quota` units are sold.
    sell: str | None = None
    sell_at: str | None = None
    quota: int = 0
    waypoint: str | None = None  # where to mine; None: picked per good (cached surveys, else deposit traits)
    survey: bool = True  # miners with a surveyor survey when no valid survey with the good is cached
    keep: list[str] = list(DEFAULT_KEEP)
    poll: timedelta = DEFAULT_POLL
    max_wait: timedelta = DEFAULT_MAX_WAIT
    max_restarts: int = 3  # restarts of one ship's child in a row (without progress in between) before giving up

    # The ships and the contract, as last seen.
    system: str | None = None
    position: str | None = None  # the first miner's (to pick a waypoint near it)
    accepted: bool = False
    fulfilled: bool = False
    good: str | None = None  # the term being worked
    destination: str | None = None
    need: int = 0  # units of it still to deliver, as last read
    mine_at: str | None = None  # the waypoint mined for `good`
    picked_by: str | None = None  # given / surveys / traits

    # Children.
    restarts: dict[str, int] = {}
    restart_at: dict[str, datetime] = {}  # ship -> when its failed child is restarted (the parent holds the ship)
    given_up: list[str] = []
    problems: dict[str, str] = {}
    stopping: bool = False  # asking the children to stop (term delivered, or no miner / hauler left)
    stop_reason: str | None = None
    failure: str | None = None  # set when stopping because the job cannot go on

    # Bookkeeping, summed from finished children.
    extracted: int = 0
    transferred: int = 0
    delivered: int = 0
    jettisoned: dict[str, int] = {}
    surveys_made: int = 0
    sold: int = 0
    earned: int = 0  # contract payments, and sales

    def claims(self) -> set[str]:
        claims = {contract_lease(self.contract_id)} if self.contract_id is not None and self.sell is None else set()
        if self.phase in SPAWNED:
            return claims | {ship_lease(ship) for ship in self.restart_at}
        if self.phase in (MinePhase.CHECK, MinePhase.SAW_CHECK, MinePhase.FULFILL):
            return claims
        return claims | {ship_lease(ship) for ship in [*self.miners, *self.haulers]}


def _open_term(contract: Contract) -> ContractOrder | None:
    return next((t for t in contract.terms.deliver or [] if t.unitsFulfilled < t.unitsRequired), None)


def _usable(contract: Contract, now: datetime) -> bool:
    if contract.type != "PROCUREMENT" or contract.fulfilled or contract.terms.deadline <= now:
        return False
    return contract.accepted or contract.deadlineToAccept is None or contract.deadlineToAccept > now


def _see_contract(s: MineContractState, contract: Contract) -> None:
    if contract.type != "PROCUREMENT":
        raise MiningError(f"contract {contract.id} is a {contract.type} contract; only PROCUREMENT can be mined")
    s.contract_id = contract.id
    s.accepted, s.fulfilled = contract.accepted, contract.fulfilled
    term = _open_term(contract)
    if term is None:
        s.need = 0
        return
    if term.tradeSymbol != s.good:
        s.mine_at = None  # a new good: pick its waypoint again (unless one is given)
    s.good, s.destination = term.tradeSymbol, term.destinationSymbol
    s.need = term.unitsRequired - term.unitsFulfilled


def _pick_from_surveys(s: MineContractState, ctx: StepContext) -> str | None:
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "waypoint_yield"):
        return None
    yields = reader.waypoint_yield(s.system, s.good, ctx.clock.now() + SURVEY_MARGIN)
    return yields[0].waypoint if yields else None


def _mine_next(s: MineContractState, ctx: StepContext) -> Outcome:
    """After a contract read: what the contract needs next."""
    if s.fulfilled:
        return None
    if s.need <= 0:
        return MinePhase.FULFILL
    if s.mine_at is None:
        if s.waypoint is not None:
            s.mine_at, s.picked_by = s.waypoint, "given"
        elif (found := _pick_from_surveys(s, ctx)) is not None:
            s.mine_at, s.picked_by = found, "surveys"
        else:
            return MinePhase.WAYPOINTS
    if not s.accepted:
        return MinePhase.ACCEPT
    return MinePhase.SPAWN


def _miner(s: MineContractState, ship: str) -> MinerState:
    return MinerState(ship=ship, waypoint=s.mine_at, good=s.good, haulers=s.haulers, keep=s.keep, survey=s.survey,
                      poll=s.poll)


def _hauler(s: MineContractState, ship: str) -> HaulerState:
    selling = s.sell is not None
    return HaulerState(ship=ship, waypoint=s.mine_at, contract_id=None if selling else s.contract_id, good=s.good,
                       destination=s.destination, quota=s.quota if selling else 0, haulers=s.haulers,
                       miners=s.miners, max_wait=s.max_wait, poll=s.poll)


def _child(s: MineContractState, ship: str) -> BaseState:
    return _miner(s, ship) if ship in s.miners else _hauler(s, ship)


async def mine_fetch_ships(s: MineContractState, ctx: StepContext) -> Outcome:
    return Call(FetchShipsState(), then=MinePhase.SAW_SHIPS)


async def mine_saw_ships(s: MineContractState, ctx: StepContext) -> Outcome:
    ships = {ship.symbol: ship for ship in finished_sub(s, FetchShipsState).result}
    if not s.miners or not s.haulers:
        raise MiningError("needs at least one miner and one hauler")
    everyone = [*s.miners, *s.haulers]
    if len(set(everyone)) != len(everyone):
        raise MiningError(f"a ship is listed twice: miners {s.miners}, haulers {s.haulers}")
    for symbol in everyone:
        ship = ships.get(symbol)
        if ship is None:
            raise MiningError(f"no ship {symbol}")
        if s.system is None:
            s.system, s.position = ship.nav.systemSymbol, _where(ship)
        if ship.nav.systemSymbol != s.system:
            raise MiningError(f"{symbol} is in {ship.nav.systemSymbol}, not {s.system}; mining does not jump")
        if ship.cargo.capacity <= 0:
            raise MiningError(f"{symbol} has no cargo hold")
        if symbol in s.miners and not can_mine(ship.mounts):
            raise MiningError(f"{symbol} has no mining laser")
    if s.waypoint is not None and system_of(s.waypoint) != s.system:
        raise MiningError(f"{s.waypoint} is not in {s.system}")
    if s.sell is not None:
        if s.sell_at is None or system_of(s.sell_at) != s.system or s.quota <= 0:
            raise MiningError("selling needs `sell_at`, a market in the ships' system, and a positive `quota`")
        s.good, s.destination, s.need, s.accepted = s.sell, s.sell_at, s.quota, True
        return _mine_next(s, ctx)
    if s.contract_id is not None:
        return Call(FetchContractState(contract_id=s.contract_id), then=MinePhase.SAW_CONTRACT)
    return Call(FetchContractsState(), then=MinePhase.SAW_CONTRACTS)


async def mine_saw_contract(s: MineContractState, ctx: StepContext) -> Outcome:
    contract = finished_sub(s, FetchContractState).result
    if not contract.fulfilled and not _usable(contract, ctx.clock.now()):
        raise MiningError(f"contract {contract.id} can no longer be worked (deadline, or not a PROCUREMENT)")
    _see_contract(s, contract)
    return _mine_next(s, ctx)


async def mine_saw_contracts(s: MineContractState, ctx: StepContext) -> Outcome:
    now = ctx.clock.now()
    usable = sorted((c for c in finished_sub(s, FetchContractsState).result if _usable(c, now)),
                    key=lambda c: not c.accepted)
    if not usable:
        raise MiningError("no usable PROCUREMENT contract")
    _see_contract(s, usable[0])
    return _mine_next(s, ctx)


async def mine_fetch_waypoints(s: MineContractState, ctx: StepContext) -> Outcome:
    return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=MinePhase.PICK)


async def mine_pick(s: MineContractState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    s.mine_at = pick_waypoint(waypoints, [s.good], s.position)
    if s.mine_at is None:
        raise MiningError(f"no asteroid to mine in {s.system}")
    s.picked_by = "traits"
    return _mine_next(s, ctx)


async def mine_accept(s: MineContractState, ctx: StepContext) -> Outcome:
    result = await ctx.api.contracts.accept(s.contract_id)
    note_response(ctx, None, result)
    _see_contract(s, result.contract)
    s.earned += result.contract.terms.payment.onAccepted
    return _mine_next(s, ctx)


async def mine_spawn(s: MineContractState, ctx: StepContext) -> Outcome:
    s.stopping, s.stop_reason = False, None
    s.restarts, s.restart_at, s.given_up = {}, {}, []
    children = [_child(s, ship) for ship in [*s.miners, *s.haulers]]
    return Spawn(children, then=MinePhase.COLLECT, wait="any")


def _tally(s: MineContractState, child: BaseState) -> None:
    if isinstance(child, MinerState):
        s.extracted += child.extracted
        s.transferred += child.transferred
        s.surveys_made += child.surveys_made
        for good, units in child.jettisoned.items():
            s.jettisoned[good] = s.jettisoned.get(good, 0) + units
    elif isinstance(child, HaulerState):
        s.delivered += child.delivered
        s.sold += child.sold
        s.earned += child.earned


def _progressed(child: BaseState) -> bool:
    if isinstance(child, MinerState):
        return bool(child.extracted)
    return bool(getattr(child, "delivered", 0) or getattr(child, "sold", 0))


async def mine_collect(s: MineContractState, ctx: StepContext) -> Outcome:
    now = ctx.clock.now()
    for child in newly_finished_children(s, BaseState, allow_failed=True):
        _tally(s, child)
        ship = child.ship
        if s.stopping:
            continue
        if child.status is Status.DONE:
            if isinstance(child, HaulerState) and not child.stop_requested:
                done = "sold the quota of" if s.sell is not None else "delivered the last units of"
                s.stopping, s.stop_reason = True, f"{ship} {done} {s.good}"
            continue
        s.problems[ship] = child.last_error or child.status.value
        if child.status is Status.CANCELLED:
            s.given_up.append(ship)  # cancelled on its own: not restarted
            continue
        if _progressed(child):
            s.restarts[ship] = 0
        if s.restarts.get(ship, 0) >= s.max_restarts:
            s.given_up.append(ship)
        elif ctx.supervisor.leases.conflicts(s.actor_id, s.parent_id, {ship_lease(ship)}):
            s.given_up.append(ship)
            s.problems[ship] += "; the ship was taken by another actor"
        else:
            s.restart_at[ship] = now + restart_backoff(s.restarts.get(ship, 0))
    if not s.stopping:
        for role, ships in (("miner", s.miners), ("hauler", s.haulers)):
            if all(ship in s.given_up for ship in ships):
                s.stopping, s.stop_reason = True, f"every {role} was given up"
                s.failure = s.stop_reason + ": " + "; ".join(f"{ship}: {s.problems.get(ship)}" for ship in ships)
    if s.stopping:
        s.restart_at = {}
        running = running_children(s)
        if running:
            await asyncio.gather(*(ctx.supervisor.update(child, request_stop) for child in running))
            return MinePhase.COLLECT  # they finish at their next step
        if s.failure is not None:
            raise MiningError(s.failure)
        return None if s.sell is not None else MinePhase.CHECK
    due = sorted(ship for ship, when in s.restart_at.items() if when <= now)
    for ship in due:
        del s.restart_at[ship]
        s.restarts[ship] = s.restarts.get(ship, 0) + 1
    if s.restart_at:
        s.busy_until = min(s.restart_at.values())
    if due:  # the new children join the running ones; the parent's lease on their ships passes to them
        return Spawn([_child(s, ship) for ship in due], then=MinePhase.COLLECT, wait="any")
    return MinePhase.COLLECT


async def mine_check(s: MineContractState, ctx: StepContext) -> Outcome:
    return Call(FetchContractState(contract_id=s.contract_id), then=MinePhase.SAW_CHECK)


async def mine_saw_check(s: MineContractState, ctx: StepContext) -> Outcome:
    _see_contract(s, finished_sub(s, FetchContractState).result)
    return _mine_next(s, ctx)


async def mine_fulfill(s: MineContractState, ctx: StepContext) -> Outcome:
    result = await ctx.api.contracts.fulfill(s.contract_id)
    note_response(ctx, None, result)
    s.accepted, s.fulfilled = result.contract.accepted, result.contract.fulfilled
    s.earned += result.contract.terms.payment.onFulfilled
    return None


async def reconcile_mine(s: MineContractState, ctx: StepContext) -> None:
    """After accept or fulfill (applied unseen?): read the contract again. Waiting to restart: restore the timer."""
    if s.sub is not None:
        return
    if s.phase in (MinePhase.ACCEPT, MinePhase.FULFILL):
        s.phase = MinePhase.CHECK
    elif s.phase is MinePhase.COLLECT and s.restart_at:
        s.busy_until = min(s.restart_at.values())


class MineContract(Actor[MineContractState]):
    State = MineContractState
    steps = {
        MinePhase.SHIPS: mine_fetch_ships,
        MinePhase.SAW_SHIPS: mine_saw_ships,
        MinePhase.SAW_CONTRACT: mine_saw_contract,
        MinePhase.SAW_CONTRACTS: mine_saw_contracts,
        MinePhase.WAYPOINTS: mine_fetch_waypoints,
        MinePhase.PICK: mine_pick,
        MinePhase.ACCEPT: mine_accept,
        MinePhase.SPAWN: mine_spawn,
        MinePhase.COLLECT: mine_collect,
        MinePhase.CHECK: mine_check,
        MinePhase.SAW_CHECK: mine_saw_check,
        MinePhase.FULFILL: mine_fulfill,
    }
    priority = Priority.INCOME
    reconcile = staticmethod(reconcile_mine)

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, MiningError) or is_permanent_error(error)


# --- the `mine_contract` job (actors/jobs.py) ----------------------------------------------------------------------

def is_miner(ship: ShipInfo) -> bool:
    return ship.cargo_capacity > 0 and can_mine(ship.mounts)


def is_hauler(ship: ShipInfo) -> bool:
    return ship.cargo_capacity > 0 and not can_mine(ship.mounts) and ship.fuel_capacity > 0


def mine_contract_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> MineContractState | None:
    """
    Mine a contract with `miners` (default 1) mining ships and `haulers` (default 1) haulers of this ship's system,
    once that many are idle. Params (all optional): `miners`, `haulers` (counts), `contract_id`, `waypoint`, `survey`,
    `keep`, `poll` / `max_wait` (seconds). Miners: idle ships with a mining laser and a hold; haulers: idle ships with
    a hold and a tank but no laser (`JobContext.idle_ships`, by symbol). The offered ship must be one of those chosen;
    the state claims them all, so the dispatcher starts it like any job (it records it under the offered ship).
    Declines while another `mine_contract` or `contract` actor runs (the agent works one contract at a time) and while
    any actor holds the contract's lease.
    """
    want_miners, want_haulers = int(params.get("miners", 1)), int(params.get("haulers", 1))
    if not (is_miner(ship) or is_hauler(ship)):
        return None
    if any(state.kind in ("mine_contract", "contract") and not state.finished for state in context.running()):
        return None
    contract_id = params.get("contract_id")
    if contract_id is not None and context.leases.get(contract_lease(contract_id)):
        return None
    pool = [other for other in context.idle_ships.values() if other.system == ship.system]
    miners = sorted(other.symbol for other in pool if is_miner(other))[:want_miners]
    haulers = sorted(other.symbol for other in pool if is_hauler(other) and other.symbol not in miners)[:want_haulers]
    if len(miners) < want_miners or len(haulers) < want_haulers or ship.symbol not in miners + haulers:
        return None
    seconds = {key: timedelta(seconds=params[key]) for key in ("poll", "max_wait") if params.get(key) is not None}
    return MineContractState(miners=miners, haulers=haulers, contract_id=contract_id, waypoint=params.get("waypoint"),
                             survey=params.get("survey", True), keep=list(params.get("keep", DEFAULT_KEEP)),
                             **seconds)


JOBS.register("mine_contract", mine_contract_job,
              "mine a PROCUREMENT contract's good with idle miners and haulers once enough are idle (params: miners, "
              "haulers, contract_id, waypoint, survey, keep, poll, max_wait)", wants_context=True)
