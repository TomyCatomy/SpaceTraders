"""The scouting of a system (actors/scout/): its probes, their shares, and whether its first full read is done."""
from fastapi import APIRouter

from actors.scout import ScoutingView, scouting_view
from hq.deps import Cache, Services
from runtime.state import state_from_dict

router = APIRouter()


@router.get("/systems/{system}/scouting", response_model=ScoutingView, tags=["cache"])
def scouting(hq: Services, cache: Cache, system: str) -> ScoutingView:
    """The running scout probes of `system`: each one's share (`markets`), and for the scout job's (balanced) probes
    the share the current split gives it (`target`, taken after its current market); the marketplaces no probe
    scouts; and `first_read`: every marketplace priced and every shipyard read with ship prices (`complete`), to
    decide when the system's probes may move on."""
    states = [state_from_dict(a) for a in hq.dispatcher.actors() if a.get("kind") in ("scout_probe", "scout_markets")]
    return scouting_view(system, states, cache)
