"""The JumpTo actor and its steps."""
from datetime import timedelta

from actors.fetch import FetchAgentState, FetchShipState, known_ship
from actors.jump.funding import CREDITS_WAIT, ask_for_jump, release_claim
from actors.jump.state import JumpPhase, JumpState
from client.errors import is_permanent_error
from models.fleet.ship import Ship
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_jump_cooldown, note_response

CREDITS_MAX_AGE = timedelta(seconds=10)  # credits every transaction writes back, for the budget's ask


async def fetch_ship(s: JumpState, ctx: StepContext) -> Outcome:
    return Call(known_ship(s.ship, s.fresh_ship), then=JumpPhase.SAW_SHIP)


async def saw_ship(s: JumpState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchShipState)
    ship = fetched.result
    # "There already" and "still flying" are not taken from the cache: ask the server.
    if fetched.from_cache and (ship.nav.status == "IN_TRANSIT" or ship.nav.waypointSymbol == s.gate):
        s.fresh_ship = True
        return JumpPhase.SHIP
    s.fresh_ship = False
    s.location, s.nav_status = ship.nav.waypointSymbol, ship.nav.status
    s.hauls = ship.cargo.capacity > 0
    if s.nav_status == "IN_TRANSIT":
        s.busy_until = ship.nav.route.arrival  # land first, then look again
        return JumpPhase.SHIP
    if s.location == s.gate:
        release_claim(s, ctx)
        return None  # there already: a jump whose response was lost, or nothing to do
    _wait_for_cooldown(s, ship, ctx)
    return JumpPhase.CREDITS if ctx.budget is not None else _leave(s)


def _leave(s: JumpState) -> JumpPhase:
    return JumpPhase.ORBIT if s.nav_status == "DOCKED" else JumpPhase.JUMP


async def fetch_credits(s: JumpState, ctx: StepContext) -> Outcome:
    max_age = None if s.fresh_credits else CREDITS_MAX_AGE
    return Call(FetchAgentState(max_age=max_age), then=JumpPhase.SAW_CREDITS)


async def saw_credits(s: JumpState, ctx: StepContext) -> Outcome:
    credits = finished_sub(s, FetchAgentState).result.credits
    s.fresh_credits = False
    if ctx.budget is None or ask_for_jump(s, ctx, credits):
        return _leave(s)
    s.busy_until = ctx.clock.now() + CREDITS_WAIT
    return JumpPhase.CREDITS


def _wait_for_cooldown(s: JumpState, ship: Ship, ctx: StepContext) -> None:
    cooldown = ship.cooldown
    if cooldown is not None and cooldown.remainingSeconds > 0 and cooldown.expiration is not None:
        s.busy_until = cooldown.expiration


async def orbit(s: JumpState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.orbit(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status = result.nav.status
    return JumpPhase.JUMP


async def jump(s: JumpState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.jump(s.ship, s.gate)
    note_response(ctx, s.ship, result)  # nav, cooldown, credits; the ANTIMATTER into the ledger (kind JUMP)
    note_jump_cooldown(ctx, s.location, result.nav.waypointSymbol, result.cooldown.totalSeconds)
    s.location, s.nav_status = result.nav.waypointSymbol, result.nav.status
    s.jumped, s.antimatter = True, result.transaction.totalPrice
    s.cooldown_until = result.cooldown.expiration
    release_claim(s, ctx)
    return None


class JumpTo(Actor[JumpState]):
    State = JumpState
    steps = {
        JumpPhase.SHIP: fetch_ship,
        JumpPhase.SAW_SHIP: saw_ship,
        JumpPhase.CREDITS: fetch_credits,
        JumpPhase.SAW_CREDITS: saw_credits,
        JumpPhase.ORBIT: orbit,
        JumpPhase.JUMP: jump,
    }

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)

    @staticmethod
    async def reconcile(s: JumpState, ctx: StepContext) -> None:
        """A jump or orbit may have been applied unseen (or refused for a cooldown): read the ship again, whose
        position then says whether the jump is done. A sub-actor waiting to be consumed is the truth already."""
        if s.sub is None:
            s.fresh_ship = s.fresh_credits = True
        if s.sub is None and s.phase in (JumpPhase.ORBIT, JumpPhase.JUMP):
            s.phase = JumpPhase.SHIP
