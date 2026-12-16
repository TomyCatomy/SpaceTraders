"""The Extraction actor: start legs, move cargo between waiting ones, send transports off."""
import asyncio
from typing import Any

from actors.extraction.closing import close_empty_sites
from actors.extraction.dispatch import absorb, due_legs
from actors.extraction.diversion import attach_to_waiting
from actors.extraction.leaving import settle_leaving, stand_bys_to_release
from actors.extraction.loans import take_offered
from actors.extraction.rates import note_guess
from actors.extraction.sizing import transport_sizing
from actors.extraction.stand import set_cargo
from actors.extraction.state import MAX_FAILURES, POLL, ExtractionError, ExtractionPhase, ExtractionState
from actors.extraction.transfers import held_stock, hold_kept, idle_takers, pick_transfer
from actors.fetch import FetchShipsState
from actors.multi_step import StandByState, release_stand_by, reread_stand_by
from actors.supply import WAKE
from client.errors import TRANSFER_TARGET_CODES, error_code, is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.parts import apply_to_parts
from runtime.state import finished_sub, running_children
from runtime.writeback import note_cargo, note_response


async def fetch_ships(s: ExtractionState, ctx: StepContext) -> Outcome:
    return Call(FetchShipsState(), then=ExtractionPhase.SAW_SHIPS)


async def saw_ships(s: ExtractionState, ctx: StepContext) -> Outcome:
    ships = {ship.symbol: ship for ship in finished_sub(s, FetchShipsState).result}
    for symbol in [x for x in s.all_ships() if x in ships]:
        ship = ships[symbol]
        s.capacity[symbol], s.speed[symbol] = ship.cargo.capacity, ship.engine.speed
        note_guess(s, symbol, ship)
        s.system = s.system or ship.nav.systemSymbol
        if symbol in s.transports and symbol not in s.legs:
            s.cargo[symbol] = {item.symbol: item.units for item in ship.cargo.inventory}
            s.location[symbol] = ship.nav.waypointSymbol
    s.unread = []
    s.busy_until = WAKE
    return ExtractionPhase.RUN


async def run(s: ExtractionState, ctx: StepContext) -> Outcome:
    s.held = held_stock(s, ctx)
    if absorb(s, ctx) or not s.sizing:
        s.sizing = transport_sizing(s, ctx)  # rates or sale points may have changed
    settle_leaving(s)
    close_empty_sites(s)
    if take_offered(s, ctx) or s.unread:
        return Call(FetchShipsState(), then=ExtractionPhase.SAW_SHIPS)  # the new ships' holds and speeds
    if s.stopping:
        return await _wind_down(s, ctx)
    await _release(ctx, s, stand_bys_to_release(s, ctx))
    await attach_to_waiting(ctx, s)  # a claim made while a transport waits for its load goes into its leg
    new = due_legs(s, ctx)
    s.awaiting_nudge = True  # a leg ready at the site nudges
    if new:
        s.busy_until = WAKE  # then look for a transfer
        return Spawn(new, then=ExtractionPhase.RUN, wait="any")
    await hold_kept(ctx, s)  # a full store: the extractors hold the kept goods themselves
    s.transfer = pick_transfer(s, ctx)
    if s.transfer is not None:
        s.busy_until = WAKE
        return ExtractionPhase.TRANSFER
    await _release(ctx, s, idle_takers(s, ctx))
    if _given_up(s):
        raise ExtractionError("every extractor was given up: " + "; ".join(s.problems))
    now = ctx.clock.now()
    s.busy_until = min([now + POLL, *(t for t in s.retry_at.values() if t > now)])
    return ExtractionPhase.RUN


def _given_up(s: ExtractionState) -> bool:
    every = all(s.ship_failures.get(e, 0) >= MAX_FAILURES for e in s.extractors())
    return bool(s.extractors()) and every and not running_children(s)


async def _wind_down(s: ExtractionState, ctx: StepContext) -> Outcome:
    """Stopping: release every leg's stand-bys (idempotent; what is aboard stays there), end once all ended."""
    await _release(ctx, s, list(s.legs))
    if not running_children(s):
        return None
    s.awaiting_nudge, s.busy_until = True, ctx.clock.now() + POLL
    return ExtractionPhase.RUN


async def _release(ctx: StepContext, s: ExtractionState, ships: list[str]) -> None:
    await asyncio.gather(*(ctx.supervisor.update(s.legs[ship], apply_to_parts(StandByState, release_stand_by))
                           for ship in ships))


async def transfer(s: ExtractionState, ctx: StepContext) -> Outcome:
    absorb(s, ctx)  # legs that finished since the last step
    t, s.transfer = s.transfer, None
    s.busy_until = WAKE  # then look for the next transfer
    if t["giver"] not in s.legs or t["receiver"] not in s.legs:
        return ExtractionPhase.RUN
    try:
        result = await ctx.api.fleet.transfer(t["giver"], t["good"], t["units"], t["receiver"])
    except Exception as error:
        if error_code(error) not in TRANSFER_TARGET_CODES:
            raise
        await _reread_both(ctx, s, t)  # a ship left, or has less room than it showed
        return ExtractionPhase.RUN
    await _transferred(ctx, s, t, result)
    return ExtractionPhase.RUN


async def _transferred(ctx: StepContext, s: ExtractionState, t: dict[str, Any], result) -> None:
    """Write both holds back to the cache and into both legs."""
    note_response(ctx, t["giver"], result)
    note_cargo(ctx, t["receiver"], result.targetCargo)
    holds = {t["giver"]: result.cargo, t["receiver"]: result.targetCargo}
    s.transfers += 1
    await asyncio.gather(*(ctx.supervisor.update(s.legs[ship], set_cargo(ship, {i.symbol: i.units for i in
                                                                                 cargo.inventory}))
                           for ship, cargo in holds.items() if cargo is not None))


async def _reread_both(ctx: StepContext, s: ExtractionState, t: dict[str, Any]) -> None:
    await asyncio.gather(*(ctx.supervisor.update(s.legs[ship], apply_to_parts(StandByState, reread_stand_by))
                           for ship in (t["giver"], t["receiver"]) if ship in s.legs))


class Extraction(Actor[ExtractionState]):
    State = ExtractionState
    steps = {
        ExtractionPhase.SHIPS: fetch_ships,
        ExtractionPhase.SAW_SHIPS: saw_ships,
        ExtractionPhase.RUN: run,
        ExtractionPhase.TRANSFER: transfer,
    }
    priority = Priority.INCOME

    @staticmethod
    async def reconcile(s: ExtractionState, ctx: StepContext) -> None:
        """After a failed or lost transfer both legs read their ships again; in any case look at once (nudges from
        legs that got ready are not kept across a restart)."""
        if s.phase is ExtractionPhase.TRANSFER and s.transfer is not None:
            await _reread_both(ctx, s, s.transfer)
            s.transfer = None
            s.phase = ExtractionPhase.RUN
        if s.phase is ExtractionPhase.RUN:
            s.busy_until = WAKE

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ExtractionError) or is_permanent_error(error)
