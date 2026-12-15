"""The probes' exploration through the jump gates (actors/explore/): claimed systems, probes, first-read progress."""
from fastapi import APIRouter

from actors.explore import ExploreState, ExploreView, explore_view
from hq.deps import Cache, Services
from runtime.state import state_from_dict

router = APIRouter()


@router.get("/explore", response_model=list[ExploreView], tags=["explore"])
def explore(hq: Services, cache: Cache) -> list[ExploreView]:
    """The running `explore` actors (one at a time): each claimed system (`claimed_by`, `depth`, `reached`, whether
    its first full read is `first_read_complete`, the probes there), every probe (`step`: where it is in its work,
    `target` of a trip, `supply` probes it is buying for other systems), the `frontier` of unclaimed systems the
    claimed ones lead to, credits spent on probes and the `credit_reserve` floor. Start one with `POST /actors
    {"kind": "explore", "probes": [...]}`; a finished one is at `GET /actors/{id}`."""
    states = [state_from_dict(a) for a in hq.dispatcher.actors() if a.get("kind") == "explore"]
    return [explore_view(s, cache) for s in states if isinstance(s, ExploreState)]
