"""The MineGood actor and its other steps."""
from datetime import datetime

from actors.fetch import FetchShipState
from actors.mining.extract import extract, extract_plain, extract_survey
from actors.mining.state import (
    DIRECT,
    SURVEY_MISS_EXTRACTIONS,
    MineGoodState,
    MinePhase,
    MiningError,
    _cooldown_end,
    _junk,
    _next,
    can_mine,
)
from actors.supply import see_cargo, see_ship
from actors.survey import can_survey
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.fleet.ship import Ship
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.cache import system_of
from runtime.state import finished_sub
from runtime.writeback import note_response


async def fetch_ship(s: MineGoodState, ctx: StepContext) -> Outcome:
    if s.ship is None:
        raise MiningError(f"no ship to mine {s.good} with")
    return Call(FetchShipState(ship=s.ship), then=MinePhase.SAW_SHIP)


async def saw_ship(s: MineGoodState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    _check_ship(s, ship)
    see_ship(s, ship)
    s.cooldown_until = _cooldown_end(ship.cooldown, ctx.clock.now())
    s.can_survey = can_survey(ship.mounts)
    if s.start_held is None:
        s.start_held = s.held
        s.baseline = {g: n for g, n in s.cargo.items() if g != s.good}
    return _next(s, ctx)


def _check_ship(s: MineGoodState, ship: Ship) -> None:
    if not can_mine(ship.mounts):
        raise MiningError(f"{s.ship} has no mining laser")
    if ship.cargo.capacity <= 0:
        raise MiningError(f"{s.ship} has no cargo hold")
    if system_of(s.at) != ship.nav.systemSymbol:
        raise MiningError(f"{s.at} is not in {ship.nav.systemSymbol}, where {s.ship} is")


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
    _surveyed(s, ctx, result, ctx.clock.now())
    return _next(s, ctx)


def _surveyed(s: MineGoodState, ctx: StepContext, result, now: datetime) -> None:
    """Store the surveys in the cache, if it takes them; none with the good: extract a while before the next."""
    store = getattr(ctx.cache, "store_surveys", None)
    if store is not None:
        store(result.surveys, now)
    s.surveys_made += 1
    if not any(found.share(s.good) > 0 for found in result.surveys):
        s.survey_after = s.extractions + SURVEY_MISS_EXTRACTIONS
    s.cooldown_until = _cooldown_end(result.cooldown, now)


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
