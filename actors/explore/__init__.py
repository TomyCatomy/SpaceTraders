"""
Explore: probes expand across systems through jump gates, the work done by hand until now.

`ExploreState(probes=[...], credit_reserve=500_000, max_probe_price=60_000, probes_per_system=None, max_probes=4,
max_systems=30, max_depth=6, keep_scouting=True, handover=True)` (kind `explore`), a top-level actor started with
`POST /actors` (no ship of its own beyond the `probes` it starts with) or as the `explore` job (`job.py`). It claims
its probes and `explore`, so one Explore runs at a time: **claims** (which probe holds which system) live in its
state (`systems`), one per system, so two probes never go to the same system.

The loop (`actor.py`; PLAN -> SAW_CREDITS, children `Spawn`ed with `wait="any"`; every step reads through fetch
actors or decides, nothing else):
1. **Map** (`mapping.py`): each reached system's waypoints (its JUMP_GATE: built or not), its gate's connections
   (FetchJumpGate) and each neighbour's waypoints (is its gate built?), with STATIC_MAX_AGE. Only systems whose gate
   is built, behind a built gate, are claimed (`graph.py`: `candidates`, `frontier`; within `max_depth` and
   `max_systems`).
2. **Arrival** (`moves.arrived`): a probe in a system first buys probes there (once per system): `BuyShips` with the
   probe as presence ship, `system` = the system, `credit_reserve`, `max_unit_price` = `max_probe_price` and
   under 3x the cheapest known probe price (`buying.price_limit`: an outlier yard is skipped), `then` = hold (the
   dispatcher never grabs the new ships; Explore takes them from `bought`). How many: `probes_per_system`, else one per
   unclaimed neighbour, at most `max_probes`, and no more than the credit floor allows. Nothing is bought where
   there is no shipyard, the price is an outlier or the floor would be crossed; one order at a time (`buying`).
3. **Scout** (`leg.py`, `ScoutLeg`): each probe scouts its system with the other probes there (balanced shares of
   actors/scout/, the probe's `ScoutProbe` for one round at a time) until `CacheReader.first_read(system)` is
   complete, then the leg ends (a market nobody can read for MAX_STALLS rounds is given up on).
4. **Send on** (`moves.send`): an onward probe (bought here) whose system is read claims the nearest unclaimed
   system it can reach and flies there (`TravelTo` with `allow_jump` and `via`: the gates in turn, several jumps if
   the way goes through claimed systems). The probe that claims a system stays there (`role` "stay"): it settles
   after its first read and, with `keep_scouting`, scouts for good (a `forever` leg). Systems nobody could claim
   again (a failed trip releases its claim) stay open, at most MAX_FAILURES tries per probe.
5. **Supply** (`decide._supply`): unclaimed systems with no free onward probe (a system without a shipyard selling
   probes at a normal price has none of its own) are served from the nearest claimed system that sells probes: its
   settled probe's leg is cancelled, it buys up to `max_probes` there (`supply`), the new probes fly on through
   the gates to the claimed systems' neighbours, and it scouts again. A short purchase (floor, price) blocks the
   next supply order for SUPPLY_RETRY. With no such yard at all, the first settled probe with a way on walks.

It ends DONE when nothing runs and nothing waits (with `keep_scouting` the settled probes' legs run until it is
cancelled). Bought probes stay held by the dispatcher (`HandHold`) after Explore ends: release them (`POST
/fleet/ships/release`) when done. Without a running Dispatcher nothing hands them over: `handover=False` (tests).
HQ `GET /explore` (`view.py`) shows claims, probes and first-read progress.
"""
from actors.explore.actor import Explore
from actors.explore.graph import candidates, frontier, reachable
from actors.explore.job import explore_job
from actors.explore.leg import ScoutLeg, ScoutLegState
from actors.explore.state import (
    DEFAULT_CREDIT_RESERVE,
    EXPLORE_LEASE,
    ExploreError,
    ExplorePhase,
    ExploreState,
    GateRec,
    ProbeRec,
    Step,
    SystemRec,
)
from actors.explore.view import ExploreView, explore_view

__all__ = [
    "DEFAULT_CREDIT_RESERVE", "EXPLORE_LEASE", "Explore", "ExploreError", "ExplorePhase", "ExploreState",
    "ExploreView", "GateRec", "ProbeRec", "ScoutLeg", "ScoutLegState", "Step", "SystemRec", "candidates",
    "explore_job", "explore_view", "frontier", "reachable",
]
