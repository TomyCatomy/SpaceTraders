"""The probes' exploration through the jump gates (actors/explore/): claimed systems, probes, first-read progress."""
from typing import Annotated

from fastapi import APIRouter

from actors.explore import ExploreState, ExploreView, explore_view
from hq.deps import Cache, copies_of
from runtime.state import BaseState

router = APIRouter()


@router.get("/explore", response_model=list[ExploreView], tags=["explore"])
def explore(states: Annotated[list[BaseState], copies_of("explore")], cache: Cache) -> list[ExploreView]:
    """The running `explore` actors (one at a time): each claimed system (`claimed_by`, `depth`, `reached`, whether
    its first full read is `first_read_complete`, the probes there), every probe (`step`: where it is in its work,
    `target` of a trip, `supply` probes it is buying for other systems), the `frontier` of unclaimed systems the
    claimed ones lead to, credits spent on probes . Start one with `POST /operations`
    (kind `explore`); a finished one is at `GET /actors/{id}`."""
    return [explore_view(s, cache) for s in states if isinstance(s, ExploreState)]
