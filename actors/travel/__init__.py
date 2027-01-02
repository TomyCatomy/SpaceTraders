"""
TravelTo: get a ship to any waypoint of its current system, refuelling on the way when one tank is not enough.

1. Gather, each through a fetch sub-actor (actors/fetch.py; one API call each without a cache): the ship (position,
   fuel, tank, engine speed, flight mode; the cached ship with its write-backs, else read, see `look.py`); the
   system's waypoints (all pages, 20 per request; its traits
   show the marketplaces). Markets are read only as far as the plan needs them, one per `Call` (cursor on the state),
   nearest the destination first: a market sells fuel if FUEL is in its `exports` or `exchange`. Waypoints and
   markets accept cached answers up to STATIC_MAX_AGE old.
2. Plan (actors/routing/): Dijkstra over (waypoint, fuel), fastest first, DRIFT only when no route without it exists
   (`allow_drift`, default on). With `allow_burn` (default off) hops may also fly BURN (twice CRUISE's fuel, about
   half its time): the plan is then the fastest feasible mix of BURN and CRUISE hops, with refuel stops where a BURN
   hop does not fit the tank (the BURN formulas matched a live flight). With a `time_value` (credits per second of
   the ship's time; default None: by time as above) routes are ranked by credits instead, the time at that value plus
   the fuel burned at `fuel_price` (per FUEL unit; None: the cheapest FUEL price the cache knows in the system, else
   DEFAULT_FUEL_PRICE, fixed on the state at the first plan), so BURN is flown only where the time saved is worth
   its fuel; `allow_burn` still decides whether BURN is considered at all (actors/routing/: `CostModel`).
   With `use_cargo_fuel` (default) the hold carries FUEL: bought at the first fuel station of the route, as much as
   the rest of the trip moves into the tank where no fuel is sold plus a top-up on arrival, within the hold's free
   room. With `keep_escape_fuel` (default) the ship must arrive with the escape reserve: enough fuel to cruise from
   the destination to its nearest fuel station (0 where fuel is sold), so it is never stranded there (the reserve is
   CRUISE fuel, with or without BURN). Where that is more than the tank (a far asteroid), the reserve is kept as FUEL
   in the hold instead, with `use_cargo_fuel` and room: a topped-up tank plus `escape_cargo` units, the fewest a
   CRUISE route out pours (actors/routing/escape.py); else, with `drift_escape`, DRIFT_RESERVE (1) fuel to drift out;
   else NoRouteError (`escape.py`: `escapes`, best first; the plan's `escape` and `escape_cargo` show which was
   taken, `planned_seconds` what it costs). FUEL is moved from the hold only while docked (NavigateTo docks first,
   anywhere: whether the game asks for a marketplace there is not stated by the spec).
   The fastest route ignoring fuel (in CRUISE, or BURN if allowed) is optimal as
   is when it fits the fuel on board and keeps the reserve; deciding that may need markets: none when the arrival
   fuel reaches a known fuel station, else the next nearest market until it does, or until it is clear that it cannot
   (then all markets, for a full plan). No route: NoRouteError, which this actor treats as permanent.
3. Execute: TravelTo is a SequenceActor (`SequenceBase`, actors/sequence.py) whose steps are the route's hops: each
   is a `Call(NavigateState(...))` (`build_step`) and the cursor advances when it returns. A hop flies in its planned
   flight mode, CRUISE, BURN or DRIFT (NavigateTo sets the ship's mode when it differs), docks only where the plan
   refuels, buys FUEL or refuels from cargo (as absolute targets for the FUEL in the hold, so a repeat after a crash
   never buys twice); the last hop docks if `dock`. What the previous hop learnt about the ship (status, position,
   fuel, flight mode, FUEL in the hold) is passed on, so no hop re-reads the ship.

A hop that fails is replanned from a fresh read of the ship (REPLAN), when replanning can help: the hop failed for
lack of fuel (4203: the plan's fuel was stale), or it failed only after exhausting its retries on temporary errors.
At most MAX_HOP_FAILURES such replans per trip; any other failed hop fails the trip.

Reconcile (after a restart or a failed step, once a route exists): re-read the ship and replan from where it really
is (or will be, if in transit) with the fuel it really has. By optimality the replanned route is the rest of the old
one when the ship is on it, so this both resynchronises the cursor and recovers from the ship being off-route.

Other systems (`journey.py`): a `dest` outside the ship's system fails (NoRouteError) unless `allow_jump`; with it
TravelTo `Call`s a **Journey** (`JourneyState`, kind `journey`, also startable on its own) and ends when it does.
A Journey reads the ship's system's waypoints (its JUMP_GATE) and the gate's connections (STATIC_MAX_AGE), takes the
connection into the destination's system (one jump: no routes through a third system; none -> NoRouteError), and
runs three legs as a sequence (with `via`, the gates of a path of several jumps from `jump_path`: no connection
lookup, one JumpTo per gate in turn): TravelTo our gate (in orbit), JumpTo the far gate (actors/jump/: waits out a
cooldown, orbits, jumps, buys one ANTIMATTER), TravelTo `dest` (docked if `dock`). Both TravelTo legs take this trip's
fuel options (`keep_escape_fuel`, `allow_burn`, `time_value`, ...), so the fuel and escape rules hold in each system,
and the second reads the new system's waypoints and markets through the fetch actors. Each leg is crash-safe on its own
(TravelTo replans from the ship's real position; JumpTo never jumps twice).

With `trade` (opt-in, off by default; also switched on by an operation's `route_trade`, `trading.py`) the trip calls
actors/along at each market it visits anyway: it sells what it bought there and buys what a later stop pays more for.
Lots the destination does not take are sold by SellCargo and the trip replans back.
"""
from actors.travel.actor import TravelTo
from actors.travel.escape import CARGO, CRUISE, DRIFT, NONE, escapes
from actors.travel.journey import Journey, JourneyPhase, JourneyState
from actors.travel.state import MAX_HOP_FAILURES, STATIC_MAX_AGE, WAYPOINTS_MAX_AGE, TravelPhase, TravelState

__all__ = [
    "CARGO", "CRUISE", "DRIFT", "Journey", "JourneyPhase", "JourneyState", "MAX_HOP_FAILURES", "NONE",
    "STATIC_MAX_AGE", "WAYPOINTS_MAX_AGE", "TravelPhase", "TravelState", "TravelTo", "escapes",
]
