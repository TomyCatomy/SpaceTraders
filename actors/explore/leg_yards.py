"""The steps of a leg with `yards`: fly to each shipyard and read its ship prices."""
from actors.explore.leg_state import LegPhase, ScoutLegState
from actors.fetch import FetchShipyardState
from actors.travel import TravelState
from runtime.actor import Call, Outcome, StepContext
from runtime.state import finished_sub


async def at_yard(s: ScoutLegState, ctx: StepContext) -> Outcome:
    s.at = finished_sub(s, TravelState).dest
    return Call(FetchShipyardState(system=s.system, waypoint=s.at, max_age=None), then=LegPhase.READ_YARD)


async def read_yard(s: ScoutLegState, ctx: StepContext) -> Outcome:
    finished_sub(s, FetchShipyardState)
    s.yards = s.yards[1:]
    return LegPhase.PLAN
