"""The ScrapShip actor: quote, scrap, and tidy up after the ship."""
from types import SimpleNamespace

import httpx

from actors.dispatcher import DispatcherState
from actors.scrap.search import home_gate, links, saw_links, saw_system, seek
from actors.scrap.state import NoShipyard, ScrapPhase, ScrapShipState
from actors.scrap.steps import arrived, choose, fetch_ship, saw_ship, sold
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.fleet.scrap import ScrapTransaction
from runtime.actor import Actor, Outcome, StepContext
from runtime.state import BaseState
from runtime.writeback import note_response, note_scrapped


async def quote(s: ScrapShipState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.get_scrap_ship(s.ship)
    s.value = result.transaction.totalPrice
    return ScrapPhase.SCRAP


async def scrap(s: ScrapShipState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.scrap_ship(s.ship)
    note_response(ctx, s.ship, result)
    s.value = result.transaction.totalPrice
    return ScrapPhase.GONE


async def gone(s: ScrapShipState, ctx: StepContext) -> Outcome:
    if s.value is not None:  # skipped by the ledger if the scrap response already recorded it
        paid = ScrapTransaction(waypointSymbol=s.waypoint, shipSymbol=s.ship, totalPrice=s.value,
                                timestamp=ctx.clock.now())
        note_response(ctx, s.ship, SimpleNamespace(transaction=paid))
    note_scrapped(ctx, s.ship)
    running = ctx.supervisor.running() if ctx.supervisor is not None else []
    if dispatcher := next((state for state in running if isinstance(state, DispatcherState)), None):
        await ctx.supervisor.update(dispatcher.actor_id, _forget(s.ship))
        ctx.supervisor.nudge(dispatcher.actor_id)
    return None


def _forget(ship: str):
    """A dispatcher change: the ship leaves its last scan, holds and assignments."""
    def change(state: BaseState) -> None:
        state.ships = {k: v for k, v in state.ships.items() if k != ship}
        state.held = [x for x in state.held if x != ship]
        state.assignments = {k: v for k, v in state.assignments.items() if k != ship}
        state.retry_after = {k: v for k, v in state.retry_after.items() if k != ship}
    return change


class ScrapShip(Actor[ScrapShipState]):
    State = ScrapShipState
    steps = {
        ScrapPhase.SHIP: fetch_ship,
        ScrapPhase.SAW_SHIP: saw_ship,
        ScrapPhase.SOLD: sold,
        ScrapPhase.CHOOSE: choose,
        ScrapPhase.HOME_GATE: home_gate,
        ScrapPhase.LINKS: links,
        ScrapPhase.SAW_LINKS: saw_links,
        ScrapPhase.SEEK: seek,
        ScrapPhase.SAW_SYSTEM: saw_system,
        ScrapPhase.ARRIVED: arrived,
        ScrapPhase.QUOTE: quote,
        ScrapPhase.SCRAP: scrap,
        ScrapPhase.GONE: gone,
    }
    priority = Priority.INCOME

    @staticmethod
    async def reconcile(s: ScrapShipState, ctx: StepContext) -> None:
        """The scrap may have been applied unseen: a ship that is gone was scrapped, else look and travel again."""
        if s.sub is not None or s.phase not in (ScrapPhase.QUOTE, ScrapPhase.SCRAP):
            return
        try:
            await ctx.api.fleet.get_ship(s.ship)
        except httpx.HTTPStatusError as error:
            if error.response.status_code != 404:
                raise
            s.phase = ScrapPhase.GONE
            return
        s.phase = ScrapPhase.SHIP

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, NoShipyard) or is_permanent_error(error)
