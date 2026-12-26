"""
TravelTo's look at the ship as a trip starts: the cached ship, where it can be trusted, instead of a GET.

Every action that changes a ship writes its response back (runtime/writeback.py), so the cached ship is current however
long ago it was read in full; SHIP_MAX_AGE since that read bounds what a lost write-back can leave behind (fleet list
reads renew it far more often). The ship is read after all when the cache has no full read of it, when the cache shows
it in another system than `dest` (unless the trip may jump there), or already at `dest` (a trip that would move nothing
must not rest on the cache, unless a jump follows: a Journey's leg to the gate, as JumpTo reads the ship itself).
A hop that fails on a plan made from the cached ship is replanned from a fresh read (`TravelState.step_failed`).
"""
from datetime import timedelta

from actors.fetch import FetchShipState
from actors.jump import system_of
from actors.travel.state import TravelPhase, TravelState
from models.fleet.ship import ShipNav
from runtime.actor import Call, Outcome, StepContext

SHIP_MAX_AGE = timedelta(hours=6)


async def fetch_ship(s: TravelState, ctx: StepContext) -> Outcome:
    order = FetchShipState(ship=s.ship, max_age=SHIP_MAX_AGE, written_back=True)
    return Call(order, then=TravelPhase.WAYPOINTS)


def usable(s: TravelState, nav: ShipNav) -> bool:
    """Whether the trip `s` may be planned from a cached `nav`."""
    at = nav.route.destination.symbol if nav.status == "IN_TRANSIT" else nav.waypointSymbol
    if nav.systemSymbol != system_of(s.dest):
        return s.allow_jump
    return at != s.dest or s.jumps_next
