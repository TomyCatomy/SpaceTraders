"""
MineGood: the mining acquisition. One ship with a mining laser extracts `good` at the asteroid `at` until it has
gained `units` of it, or its hold is full (`AcquireState`, actors/supply.py).

`MineGoodState` (kind `acquire_mine`):
1. Read the ship (fresh): no laser or no hold fails (MiningError). The first read fixes `start_held` and `baseline`,
   the other goods it already carries (never jettisoned).
2. Travel to `at` (`dock=False`; no FUEL bought into the hold), read the ship again, orbit if needed.
3. Loop: jettison the yields nobody wants (any good above its baseline but the good and `keep`, one good per step);
   survey when the ship has a surveyor, a cache keeps surveys and no valid cached survey has the good (after a survey
   without it, extract `SURVEY_MISS_EXTRACTIONS` times before surveying again); extract once the reactor cooldown is
   over (waited out with `busy_until`), with the best valid cached survey for the good, if any. A survey the server
   refuses as unusable (`SURVEY_UNUSABLE_CODES`, or of another waypoint) is dropped from the cache and the next best
   one is used.
4. DONE in orbit at `at` once it gained `units` (`cut_supply` may lower it meanwhile), or the hold is full.

Crash safety: every decision comes from the hold as last read, `start_held` and `baseline` (fixed), never a counter;
after a failed or lost orbit, jettison, survey or extraction reconcile re-reads the ship (cargo, position, cooldown),
so an extraction applied unseen shows as cargo and its cooldown is waited out. Surveys are never stored on the state:
it keeps a signature and loads the survey from the cache.

MultiStepSupplier (actors/multi_step.py) uses it as the first step of a mining supply line: miners extract, then hand
the good to haulers at the asteroid.
"""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from actors.fetch import FetchShipState
from actors.supply import AcquireState, free_room, see_cargo, see_ship
from actors.survey import can_survey
from actors.travel import TravelState
from client.errors import SURVEY_UNUSABLE_CODES, SURVEY_WRONG_WAYPOINT, error_code, is_permanent_error
from client.scheduler import Priority
from models.fleet.ship import Mount, ShipCooldown
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.cache import system_of
from runtime.state import finished_sub
from runtime.writeback import note_response

SURVEY_MARGIN = timedelta(seconds=30)  # a survey used for extracting must stay valid at least this much longer
SURVEY_MISS_EXTRACTIONS = 3  # after a survey without the good, extract this often before surveying again
DEFAULT_KEEP = ("FUEL",)  # goods never jettisoned besides the one mined


class MiningError(Exception):
    """A mining order that cannot work (no mining laser, no hold, another system). Permanent."""


def can_mine(mounts: list[Mount] | list[str]) -> bool:
    """Whether a ship with these mounts (models or symbols) has a mining laser."""
    return any((m if isinstance(m, str) else m.symbol).startswith("MOUNT_MINING_LASER") for m in mounts)


def _cooldown_end(cooldown: ShipCooldown | None, now: datetime) -> datetime | None:
    if cooldown is None or cooldown.remainingSeconds <= 0:
        return None
    return cooldown.expiration or now + timedelta(seconds=cooldown.remainingSeconds)


class MinePhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    ORBIT = "ORBIT"
    JETTISON = "JETTISON"
    SURVEY = "SURVEY"
    EXTRACT = "EXTRACT"  # wait out the cooldown, choose a survey
    EXTRACT_PLAIN = "EXTRACT_PLAIN"
    EXTRACT_SURVEY = "EXTRACT_SURVEY"


DIRECT = frozenset({MinePhase.ORBIT, MinePhase.JETTISON, MinePhase.SURVEY, MinePhase.EXTRACT, MinePhase.EXTRACT_PLAIN,
                    MinePhase.EXTRACT_SURVEY})


class MineGoodState(AcquireState):
    kind: Literal["acquire_mine"] = "acquire_mine"
    phase: MinePhase = MinePhase.SHIP

    keep: list[str] = list(DEFAULT_KEEP)  # other goods it never jettisons
    survey: bool = True  # with a surveyor mount and a cache: survey when no valid survey with the good is cached

    baseline: dict[str, int] = {}  # other goods aboard at the first read: never jettisoned
    cooldown_until: datetime | None = None  # server time
    can_survey: bool = False
    survey_signature: str | None = None  # the survey chosen for the next extraction (loaded from the cache)
    survey_after: int = 0  # survey again only once `extractions` reaches this

    # Bookkeeping (a request whose response was lost is not counted).
    extractions: int = 0
    extracted: int = 0  # units of the good
    jettisoned: dict[str, int] = {}
    surveys_made: int = 0
    surveys_dropped: int = 0
    last_yield: str | None = None


def _junk(s: MineGoodState) -> list[str]:
    return sorted(g for g, n in s.cargo.items()
                  if g != s.good and g not in s.keep and n > s.baseline.get(g, 0))


def _reader(ctx: StepContext) -> Any:
    reader = getattr(ctx.cache, "reader", None)
    return reader if reader is not None and hasattr(reader, "best_survey") else None


def _wants_survey(s: MineGoodState, ctx: StepContext, now: datetime) -> bool:
    if not (s.survey and s.can_survey and s.extractions >= s.survey_after):
        return False
    reader = _reader(ctx)
    if reader is None or getattr(ctx.cache, "store_surveys", None) is None:
        return False  # nowhere to keep surveys
    return reader.best_survey(s.at, s.good, now + SURVEY_MARGIN) is None


def _next(s: MineGoodState, ctx: StepContext) -> Outcome:
    if s.location != s.at or s.nav_status == "IN_TRANSIT":
        return Call(TravelState(ship=s.ship, dest=s.at, dock=False, use_cargo_fuel=False), then=MinePhase.ARRIVED)
    if s.nav_status != "IN_ORBIT":
        return MinePhase.ORBIT
    if _junk(s):
        return MinePhase.JETTISON
    if s.held >= s.start_held + s.units or free_room(s) <= 0:
        return None
    return MinePhase.SURVEY if _wants_survey(s, ctx, ctx.clock.now()) else MinePhase.EXTRACT


async def fetch_ship(s: MineGoodState, ctx: StepContext) -> Outcome:
    if s.ship is None:
        raise MiningError(f"no ship to mine {s.good} with")
    return Call(FetchShipState(ship=s.ship), then=MinePhase.SAW_SHIP)


async def saw_ship(s: MineGoodState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    if not can_mine(ship.mounts):
        raise MiningError(f"{s.ship} has no mining laser")
    if ship.cargo.capacity <= 0:
        raise MiningError(f"{s.ship} has no cargo hold")
    if system_of(s.at) != ship.nav.systemSymbol:
        raise MiningError(f"{s.at} is not in {ship.nav.systemSymbol}, where {s.ship} is")
    see_ship(s, ship)
    s.cooldown_until = _cooldown_end(ship.cooldown, ctx.clock.now())
    s.can_survey = can_survey(ship.mounts)
    if s.start_held is None:
        s.start_held = s.held
        s.baseline = {g: n for g, n in s.cargo.items() if g != s.good}
    return _next(s, ctx)


async def arrived(s: MineGoodState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return MinePhase.SHIP  # FUEL may be in the hold, and a refuel stop may have left it docked: read it


async def orbit(s: MineGoodState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.orbit(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status = result.nav.status
    return _next(s, ctx)


async def jettison(s: MineGoodState, ctx: StepContext) -> Outcome:
    good = _junk(s)[0]
    units = s.cargo[good] - s.baseline.get(good, 0)
    result = await ctx.api.fleet.jettison(s.ship, good, units)
    note_response(ctx, s.ship, result)
    see_cargo(s, result.cargo)
    s.jettisoned[good] = s.jettisoned.get(good, 0) + units
    return _next(s, ctx)


async def survey(s: MineGoodState, ctx: StepContext) -> Outcome:
    now = ctx.clock.now()
    if s.cooldown_until is not None and s.cooldown_until > now:
        s.busy_until = s.cooldown_until
        return MinePhase.SURVEY
    result = await ctx.api.fleet.create_survey(s.ship)
    note_response(ctx, s.ship, result)
    now = ctx.clock.now()
    store = getattr(ctx.cache, "store_surveys", None)
    if store is not None:
        store(result.surveys, now)
    s.surveys_made += 1
    if not any(found.share(s.good) > 0 for found in result.surveys):
        s.survey_after = s.extractions + SURVEY_MISS_EXTRACTIONS
    s.cooldown_until = _cooldown_end(result.cooldown, now)
    return _next(s, ctx)


async def extract(s: MineGoodState, ctx: StepContext) -> Outcome:
    """Wait out the cooldown, then choose how to extract: with the best valid cached survey for the good, if any."""
    now = ctx.clock.now()
    if s.cooldown_until is not None and s.cooldown_until > now:
        s.busy_until = s.cooldown_until
        return MinePhase.EXTRACT
    reader = _reader(ctx)
    best = None if reader is None else reader.best_survey(s.at, s.good, now + SURVEY_MARGIN)
    s.survey_signature = None if best is None else best.signature
    return MinePhase.EXTRACT_PLAIN if best is None else MinePhase.EXTRACT_SURVEY


def _extracted(s: MineGoodState, ctx: StepContext, result: Any) -> Outcome:
    note_response(ctx, s.ship, result)
    got = result.extraction.yield_
    see_cargo(s, result.cargo)
    s.cooldown_until = _cooldown_end(result.cooldown, ctx.clock.now())
    s.extractions += 1
    if got.symbol == s.good:
        s.extracted += got.units
    s.last_yield = f"{got.units} {got.symbol}" + (f" (survey {s.survey_signature})" if s.survey_signature else "")
    s.survey_signature = None
    return _next(s, ctx)


async def extract_plain(s: MineGoodState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.extract(s.ship)
    return _extracted(s, ctx, result)


async def extract_survey(s: MineGoodState, ctx: StepContext) -> Outcome:
    reader = _reader(ctx)
    view = None if reader is None or s.survey_signature is None else reader.survey(s.survey_signature)
    if view is None or view.expiration <= ctx.clock.now():
        return MinePhase.EXTRACT  # gone from the cache meanwhile: choose again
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
        return MinePhase.EXTRACT  # the next best survey, or none
    return _extracted(s, ctx, result)


class MineGood(Actor[MineGoodState]):
    State = MineGoodState
    steps = {
        MinePhase.SHIP: fetch_ship,
        MinePhase.SAW_SHIP: saw_ship,
        MinePhase.ARRIVED: arrived,
        MinePhase.ORBIT: orbit,
        MinePhase.JETTISON: jettison,
        MinePhase.SURVEY: survey,
        MinePhase.EXTRACT: extract,
        MinePhase.EXTRACT_PLAIN: extract_plain,
        MinePhase.EXTRACT_SURVEY: extract_survey,
    }
    priority = Priority.INCOME

    @staticmethod
    async def reconcile(s: MineGoodState, ctx: StepContext) -> None:
        """After a direct request that may have been applied unseen: re-read the ship (SHIP)."""
        if s.sub is None and s.phase in DIRECT:
            s.phase = MinePhase.SHIP

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, MiningError) or is_permanent_error(error)
