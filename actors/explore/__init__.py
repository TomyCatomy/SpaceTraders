"""
Explore: probes expand across systems through jump gates, the work done by hand until now.

`ExploreState(probes=[...], max_probe_price=60_000, probes_per_system=None, max_probes=None,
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
   probe as presence ship, `system` = the system, `max_unit_price` = `max_probe_price` and under 3x the cheapest
   known probe price (`buying.price_limit`: an outlier yard is skipped), `then` = hold (the dispatcher never grabs the
   new ships; Explore takes them from `bought`). How many: all that are wanted now and no free probe serves
   (`buying.wanted_now`; `probes_per_system` if set), under `max_probes` if set, and no more than the credits allow.
   One order per system at a time; orders in other systems run beside it (`local` BuyShips).
3. **Scout** (`leg.py`, `ScoutLeg`): each probe scouts its system with the other probes there (balanced shares of
   actors/scout/, the probe's `ScoutProbe` for one round at a time) until `CacheReader.first_read(system)` is
   complete, then the leg ends (a market nobody can read for MAX_STALLS rounds is given up on).
4. **Send on** (`moves.send`): an onward probe (bought here) whose system is read claims the nearest unclaimed
   system it can reach and flies there (`TravelTo` with `allow_jump` and `via`: the gates in turn, several jumps if
   the way goes through claimed systems). The probe that claims a system stays there (`role` "stay"): it settles
   after its first read and, with `keep_scouting`, scouts for good (a `forever` leg). Systems nobody could claim
   again (a failed trip releases its claim) stay open, at most MAX_FAILURES tries per probe.
5. **Supply** (`decide._supply`): unclaimed or short systems no free probe can serve are each served from the yard
   they are cheapest to import from (`source.py`: the price there, the jumps, and `probe_time_value` credits a second
   of the way), at any price: a settled probe there has its leg cancelled, buys (`supply`, paying up to where the
   next source would be cheaper), and scouts again; the new probes fly to where they were chosen for (`dest`).
   Arrival orders go first. A yard over `price_limit` still sells to its arrival order where it is the cheapest
   source. A short purchase blocks that system alone for SUPPLY_RETRY (not one whose price rose over the cap: the
   next round picks again). With no yard at all, the first settled probe with a way on walks.

6. **Balance** (`needs.py`, `balance.py`): a read system needs `actors.scout.probe_need` probes (the fewest that
   re-read its markets worth it within `probe_refresh`; one where nothing can be traded inside it; none where only
   fuel is traded), less what others scout there (home). Settled probes beyond that move to a system short of them,
   else claim one, if the jumps cost no more than a new probe's; else they are parked (no leg). Only what no probe
   can serve is bought.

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
    "EXPLORE_LEASE", "Explore", "ExploreError", "ExplorePhase", "ExploreState",
    "ExploreView", "GateRec", "ProbeRec", "ScoutLeg", "ScoutLegState", "Step", "SystemRec", "candidates",
    "explore_job", "explore_view", "frontier", "reachable",
]
