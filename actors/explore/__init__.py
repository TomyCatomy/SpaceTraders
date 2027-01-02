"""
Explore: probes expand across systems through jump gates, the work done by hand until now.

`ExploreState(probes=[...], max_probe_price=60_000, probes_per_system=None, max_probes=5,
max_systems=30, max_depth=6, reread_age=3600, keep_scouting=True, handover=True)` (kind `explore`), a top-level actor
started with
`POST /actors` (no ship of its own beyond the `probes` it starts with) or as the `explore` job (`job.py`). It claims
its probes and `explore`, so one Explore runs at a time: **claims** (which probe holds which system) live in its
state (`systems`), one per system, so two probes never go to the same system.

The loop (`actor.py`; PLAN -> SAW_CREDITS, children `Spawn`ed with `wait="any"`; every step reads through fetch
actors or decides, nothing else):
1. **Map** (`mapping.py`): each reached system's waypoints (its JUMP_GATE: built or not), its gate's connections
   (FetchJumpGate) and each neighbour's waypoints (is its gate built?), with STATIC_MAX_AGE. Only systems whose gate
   is built, behind a built gate, are claimed (`graph.py`: `candidates`, `frontier`; within `max_depth` and
   `max_systems`). A gate under construction is
   looked at again every `mapping.RECHECK` (4 h), by reading that waypoint alone.
2. **Arrival** (`moves.arrived`): a probe in a system places the order it was given (below). Else, the probe that
   stays there first beelines to its shipyards while no probe price is known there (`yards.beeline`, a `ScoutLeg`
   with `yards`), so the yard is a source at once and what the system needs is bought before the probe goes on;
   meanwhile no other yard is asked for it. Else it scouts.
3. **Scout** (`leg.py`, `ScoutLeg`): each probe scouts its system with the other probes there (balanced shares of
   actors/scout/, the probe's `ScoutProbe` for one round at a time) until `CacheReader.first_read(system)` is
   complete, then the leg ends (a market nobody can read for MAX_STALLS rounds is given up on).
4. **Send on** (`moves.send`): an onward probe (bought here) whose system is read claims the unclaimed
   system it can reach that is worth most per jump (**claim order**, below) and flies there (`TravelTo` with
   `allow_jump` and `via`: the gates in turn, several jumps if the way goes through claimed systems). The probe that
   claims a system stays there (`role` "stay"): it settles after its first read and, with `keep_scouting`, scouts
   for good (a `forever` leg). Systems nobody could claim again (a failed trip releases its claim) stay open, at
   most MAX_FAILURES tries per probe.
5. **Buying** (`purchases.assign`): the unclaimed or short systems no free probe can serve are each given to the
   yard they are cheapest to import from (`source.py`: the price there, `price_step` higher for each probe it is
   already asked for, the jumps, and `probe_time_value` credits a second of the way, the buying probe's flight to
   the yard included, `flight.py`). A system that sells cheaper and sooner than an order under way elsewhere buys
   its own probe instead of waiting for that one (`reclaim.py`). A yard with no known probe
   price is never a source (`yards.py`). Each yard's order holds at most `max_probes` (`probes_per_system` for the
   first one of a system), its own system's first, and what the credits cover: a probe there has its leg cancelled,
   buys (paying up to where the next source would be cheaper; with no other, `buying.price_limit`:
   `max_probe_price` and under 3x the cheapest known price, any price where the yard is known to ask more), `then`
   = hold (the dispatcher never grabs the new ships), and scouts again; the new probes fly to where they were chosen
   for (`dest`). One order per system at a time; orders in other systems run beside it (`local` BuyShips). A short
   purchase blocks that system alone for SUPPLY_RETRY (not one whose price rose over the cap: the next round picks
   again). With no yard at all, the first settled probe with a way on walks. It decides again when a child ends,
   and every `poll` without that.

6. **Balance** (`needs.py`, `balance.py`): a read system needs `actors.scout.probe_need` probes (the fewest that
   re-read its markets worth it within
   a round (`round_every`); one where nothing can be traded inside it; none where only
   fuel is traded), less what others scout there (home). That need flips with the refresh tiers and the stations, so a
   probe is **spare** only beyond the most its system needed in the last `spare_after` (2 h; 0: the need now;
   `need_history.py`, kept on the state; after a start, or a gap as long, nothing is spare for that long). Settled
   spare probes move to a system short of them now, else claim one, if the jumps cost no more than a new probe's;
   else they are parked (no leg). What no spare probe can serve is bought: a short system gets a new probe rather
   than one its neighbour may want back.

**Claim order** (`claim_order`, live): `goods` (default) claims by the tradeable goods within 2 jumps per jump
(`goods.py`: each export of the system with an importer within reach, and each import with an exporter, weighted by
the good's typical spread and trade volume, 0.6 a jump); `markets` by markets per jump, as before. The listings of
unclaimed neighbours' markets come from a child (`listings.py`: one read without a ship at a time, BACKGROUND,
`goods_reads_per_minute`, 6; `goods_round.py`), only of markets not cached. A system with a market not listed counts
its markets at the listed systems' average.

It ends DONE when nothing runs and nothing waits (with `keep_scouting` the settled probes' legs run until it is
cancelled). Bought probes stay held by the dispatcher (`HandHold`) after Explore ends: release them (`POST
/fleet/ships/release`) when done. Without a running Dispatcher nothing hands them over: `handover=False` (tests).
HQ `GET /explore` (`view.py`) shows claims, probes and first-read progress.
"""
from actors.explore.actor import Explore
from actors.explore.graph import candidates, frontier, reachable
from actors.explore.job import explore_job
from actors.explore.leg import ScoutLeg, ScoutLegState
from actors.explore.listings import Listings, ListingsState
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
    "ExploreView", "GateRec", "Listings", "ListingsState",
    "ProbeRec", "ScoutLeg", "ScoutLegState", "Step", "SystemRec", "candidates",
    "explore_job", "explore_view", "frontier", "reachable",
]
