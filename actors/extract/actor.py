"""The ExtractCargo actor and its other steps."""
from actors.extract.state import (
    DIRECT,
    ExtractCargoState,
    ExtractError,
    ExtractPhase,
    _junk,
    _next,
    cooldown_end,
    extractor_mounts,
    yield_guess,
)
from actors.extract.steps import extract, extract_plain, extract_survey, siphon
from actors.fetch import FetchShipState
from actors.supply import see_cargo, see_ship
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.fleet.ship import Ship
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.cache import system_of
from runtime.state import finished_sub
from runtime.writeback import note_response


async def fetch_ship(s: ExtractCargoState, ctx: StepContext) -> Outcome:
    if s.ship is None:
        raise ExtractError(f"no ship to extract at {s.at} with")
    return Call(FetchShipState(ship=s.ship), then=ExtractPhase.SAW_SHIP)


async def saw_ship(s: ExtractCargoState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    _check_ship(s, ship)
    see_ship(s, ship)
    s.cooldown_until = cooldown_end(ship.cooldown, ctx.clock.now())
    s.guess = min(yield_guess(ship.mounts, s.mode), ship.cargo.capacity)
    return _next(s, ctx)


def _check_ship(s: ExtractCargoState, ship: Ship) -> None:
    if not extractor_mounts(ship.mounts, s.mode):
        raise ExtractError(f"{s.ship} has no mount to {s.mode.lower()} with")
    if ship.cargo.capacity <= 0:
        raise ExtractError(f"{s.ship} has no cargo hold")
    if system_of(s.at) != ship.nav.systemSymbol:
        raise ExtractError(f"{s.at} is not in {ship.nav.systemSymbol}, where {s.ship} is")


async def arrived(s: ExtractCargoState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return ExtractPhase.SHIP  # a refuel stop may have left it docked: read it


async def orbit(s: ExtractCargoState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.orbit(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status = result.nav.status
    return _next(s, ctx)


async def jettison(s: ExtractCargoState, ctx: StepContext) -> Outcome:
    good = _junk(s)[0]
    units = s.cargo[good]
    result = await ctx.api.fleet.jettison(s.ship, good, units)
    note_response(ctx, s.ship, result)
    see_cargo(s, result.cargo)
    s.jettisoned[good] = s.jettisoned.get(good, 0) + units
    return _next(s, ctx)


class ExtractCargo(Actor[ExtractCargoState]):
    State = ExtractCargoState
    steps = {
        ExtractPhase.SHIP: fetch_ship,
        ExtractPhase.SAW_SHIP: saw_ship,
        ExtractPhase.ARRIVED: arrived,
        ExtractPhase.ORBIT: orbit,
        ExtractPhase.JETTISON: jettison,
        ExtractPhase.EXTRACT: extract,
        ExtractPhase.EXTRACT_PLAIN: extract_plain,
        ExtractPhase.EXTRACT_SURVEY: extract_survey,
        ExtractPhase.SIPHON: siphon,
    }
    priority = Priority.INCOME

    @staticmethod
    async def reconcile(s: ExtractCargoState, ctx: StepContext) -> None:
        """After a request that may have been applied unseen: re-read the ship (cargo, position, cooldown)."""
        if s.sub is None and s.phase in DIRECT:
            s.phase = ExtractPhase.SHIP

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ExtractError) or is_permanent_error(error)
