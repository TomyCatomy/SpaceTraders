"""The SupplyConstruction actor and its steps."""
from actors.construction.state import (
    ConstructionError,
    SupplyConstructionState,
    SupplyPhase,
    next_phase,
    see_cargo,
    see_ship,
    see_site,
    units_to_supply,
)
from actors.fetch import FetchConstructionState, FetchShipState
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.cache import system_of
from runtime.state import finished_sub
from runtime.writeback import note_response


async def fetch_ship(s: SupplyConstructionState, ctx: StepContext) -> Outcome:
    if s.ship is None:
        raise ConstructionError("no ship to supply with")
    return Call(FetchShipState(ship=s.ship), then=SupplyPhase.SAW_SHIP)


async def saw_ship(s: SupplyConstructionState, ctx: StepContext) -> Outcome:
    see_ship(s, finished_sub(s, FetchShipState).result)
    if s.cargo.get(s.good, 0) <= 0:
        return None  # nothing aboard to supply: no need to read the site
    return Call(FetchConstructionState(system=system_of(s.site), waypoint=s.site), then=SupplyPhase.SAW_SITE)


async def saw_site(s: SupplyConstructionState, ctx: StepContext) -> Outcome:
    see_site(s, finished_sub(s, FetchConstructionState).result)
    if s.max_units is not None and s.target is None:
        s.target = s.fulfilled + max(0, s.max_units)
    return next_phase(s)


async def arrived(s: SupplyConstructionState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return SupplyPhase.SHIP  # where it is and what the trip left in the hold, from a fresh read


async def supply(s: SupplyConstructionState, ctx: StepContext) -> Outcome:
    units = units_to_supply(s)
    result = await ctx.api.systems.supply_construction(system_of(s.site), s.site, s.ship, s.good, units)
    note_response(ctx, s.ship, result)
    see_site(s, result.construction)
    see_cargo(s, result.cargo)
    s.dropped += units
    return next_phase(s)


class SupplyConstruction(Actor[SupplyConstructionState]):
    State = SupplyConstructionState
    steps = {
        SupplyPhase.SHIP: fetch_ship,
        SupplyPhase.SAW_SHIP: saw_ship,
        SupplyPhase.SAW_SITE: saw_site,
        SupplyPhase.ARRIVED: arrived,
        SupplyPhase.SUPPLY: supply,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ConstructionError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: SupplyConstructionState, ctx: StepContext) -> None:
        """A supply may have been applied unseen: re-read the ship and the site (`target` stays, so the cap holds)."""
        if s.sub is None and s.phase is SupplyPhase.SUPPLY:
            s.phase = SupplyPhase.SHIP
