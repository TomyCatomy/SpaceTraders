"""
TravelTo's look at the ship as a trip starts: the cached ship, where it can be trusted, instead of a GET.

Every action that changes a ship writes its response back (runtime/writeback.py), so the cached ship is current however
long ago it was read in full; SHIP_MAX_AGE since that read bounds what a lost write-back can leave behind (fleet list
reads renew it far more often). The ship is read after all when the cache has no full read of it, when the cache shows
it in another system than `dest` (unless the trip may jump there), or already at `dest` (a trip that would move nothing
must not rest on the cache, unless a jump follows: a Journey's leg to the gate, as JumpTo looks at the ship itself).
A hop that fails on a plan made from the cached ship is replanned from a fresh read (`TravelState.step_failed`).
"""
from actors.fetch import SHIP_MAX_AGE, known_ship
from actors.jump import system_of
from actors.travel.state import TravelPhase, TravelState
from models.fleet.ship import ShipNav
from runtime.actor import Call, Outcome, StepContext

__all__ = ["SHIP_MAX_AGE", "fetch_ship", "usable"]

async def fetch_ship(s: TravelState, ctx: StepContext) -> Outcome:
    return Call(known_ship(s.ship), then=TravelPhase.WAYPOINTS)


def usable(s: TravelState, nav: ShipNav) -> bool:
    """Whether the trip `s` may be planned from a cached `nav`."""
    at = nav.route.destination.symbol if nav.status == "IN_TRANSIT" else nav.waypointSymbol
    if nav.systemSymbol != system_of(s.dest):
        return s.allow_jump
    return at != s.dest or s.jumps_next
