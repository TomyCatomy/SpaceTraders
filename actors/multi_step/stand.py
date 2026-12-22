"""The stand-by actors: go to the meeting point, orbit and wait there until the supplier ends them."""
from actors.fetch import FetchShipState
from actors.multi_step.stand_state import OfferState, ReceiveState, StandByState, StandPhase
from actors.supply import see_ship
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_response


def _stand_next(s: StandByState, ctx: StepContext) -> Outcome:
    if s.over():
        s.ready = False
        s.fulfilled = s.is_fulfilled()
        return None
    if s.location != s.at or s.nav_status == "IN_TRANSIT":
        s.ready = False
        trip = TravelState(ship=s.ship, dest=s.at, dock=False, allow_burn=s.burn, time_value=s.time_value,
                           drift_escape=s.drift_escape)
        return Call(trip, then=StandPhase.ARRIVED)
    if s.nav_status != "IN_ORBIT":
        s.ready = False
        return StandPhase.ORBIT
    return _stand_by(s, ctx)


def _stand_by(s: StandByState, ctx: StepContext) -> Outcome:
    """Wait at the meeting point; on getting there, tell the supplier."""
    if not s.ready:
        s.ready = True
        if s.supplier is not None and ctx.supervisor is not None:
            ctx.supervisor.nudge(s.supplier)
    s.awaiting_nudge = True
    return StandPhase.WAIT


async def stand_fetch_ship(s: StandByState, ctx: StepContext) -> Outcome:
    s.ready = False
    return Call(FetchShipState(ship=s.ship), then=StandPhase.SAW_SHIP)


async def stand_saw_ship(s: StandByState, ctx: StepContext) -> Outcome:
    see_ship(s, finished_sub(s, FetchShipState).result)
    return _stand_next(s, ctx)


async def stand_arrived(s: StandByState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return StandPhase.SHIP  # where it is and what the trip left in the hold, from a fresh read


async def stand_orbit(s: StandByState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.orbit(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status = result.nav.status
    return _stand_next(s, ctx)


async def stand_wait(s: StandByState, ctx: StepContext) -> Outcome:
    return _stand_next(s, ctx)  # woken by the supplier: a new hold, a release, or a stop


class StandByActor:
    """The stand-by steps, for any `StandByState` subclass: `class X(StandByActor, Actor[XState])`."""
    steps = {
        StandPhase.SHIP: stand_fetch_ship,
        StandPhase.SAW_SHIP: stand_saw_ship,
        StandPhase.ARRIVED: stand_arrived,
        StandPhase.ORBIT: stand_orbit,
        StandPhase.WAIT: stand_wait,
    }
    priority = Priority.INCOME

    @staticmethod
    async def reconcile(s: StandByState, ctx: StepContext) -> None:
        """After an orbit or a wait (a transfer applied unseen?): read the ship again before anyone transfers."""
        if s.sub is None and s.phase in (StandPhase.ORBIT, StandPhase.WAIT):
            s.phase = StandPhase.SHIP
            s.ready = False

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)


class Offer(StandByActor, Actor[OfferState]):
    State = OfferState


class Receive(StandByActor, Actor[ReceiveState]):
    State = ReceiveState
