"""
Price scouting: park probes at marketplaces and re-read their markets (and shipyards), so that prices (`tradeGoods`
and shipyard `ships`, visible only while one of our ships is there) land in the cache.

Two actors:

- `ScoutProbe` (`ScoutProbeState`): one ship, an ordered list of markets (its rotation). For each market in turn it
  flies there (`Call(TravelState(dock=False))`; probes have no fuel tank, which TravelTo handles) and reads the market
  (`Call(FetchMarketState(max_age=None))`: always the server's current answer, which the fetch actor hands to
  `StepContext.cache` if there is one; with no cache the read simply happens). At the markets listed in `shipyards`
  (those that are also shipyards; the scout job and ScoutMarkets fill it from the waypoint traits) it then reads the
  shipyard too (`Call(FetchShipyardState(max_age=None))`), so ship prices, also shown only while a ship is there,
  reach the cache as well. A pass over all its markets is a round (`current`, `visited`); a round starts at most once
  per `refresh`, so a probe parked at one market reads it once per `refresh` (one request, waited out with
  `busy_until`, no polling) and a probe rotating through a cluster never re-reads a market sooner than that. Within a
  round, the market where the probe is comes first, then never-read shipyards (no ship prices cached), then
  never-read markets (no prices), then the rest (`rotation.next_market`), so a system's first full read finishes
  fast. A probe whose next market is where it is does not travel. It never leaves a waypoint without reading its
  market (and shipyard) unless the cache shows a read under a minute old, in its share or not (`here.py`). It runs until
  cancelled, or for `max_rounds` rounds (for tests and one-off reads). With no markets it is a discovery job of the
  `scout` job: it fetches the system's waypoints into the cache and is DONE.

- `ScoutMarkets` (`ScoutMarketsState`): a system and a set of probes. It reads the ships (positions) and the
  system's waypoints (traits name the marketplaces; cached up to STATIC_MAX_AGE), assigns markets to probes
  (`assign_markets`) and `Spawn`s one `ScoutProbe` per probe that got markets, waiting for any of them
  (`wait="any"`), so it wakes whenever one finishes and restarts failed ones while the others run. It runs until
  cancelled (or, with `max_rounds`, until every probe is done or given up). Its probes keep their rotations.

The split (pure, deterministic): `split.split_tour` builds a closed tour over the markets (nearest neighbour from
the market farthest from the centre, then 2-opt) and cuts it into k arcs whose costliest rotation (a read and a
CRUISE flight per market at probe speed, back to the start) costs least, over every offset (memoized).
`shares.balanced_shares` gives each arc to a probe: the pairs whose current rotation and arc overlap most (Jaccard)
first, then the nearest; each share starts at its market nearest the probe. So running probes keep what they scout,
a newcomer gets the arc left over, and with fewer markets than probes the spare ones get none. `assign_markets` is
the same with no rotations yet (ScoutMarkets, the scout job's allow-lists).

Re-cuts (`peers.py`, `balanced` probes: the scout job's): nobody hands markets over. After every market a balanced
probe computes `system_shares` (the system's marketplaces, less what unbalanced probes and ScoutMarkets restarts
cover, split between the live balanced probes of the system, from the Supervisor) and takes its own share
(`rotation.recut`: the markets visited this round stay visited; `recuts` counts changes); the scout job computes the
same split with the idle probes as newcomers. All compute the same function, so a newcomer's share is given up by
the others at their next market, and a probe that ends (cancelled, failed, gone) leaves its markets to the others at
theirs. A probe left without a share ends DONE. Until all have re-cut a market may be read twice or wait a little.
States stored before re-cuts existed (a `cursor`) load at the same market; the top-level ones (the scout job's)
become balanced.

Which markets are worth re-reading (`worth.py`): one read once that trades nothing but FUEL
(ANTIMATTER and HYDROCARBON are ordinary goods) leaves every share;
`probe_need` is how many probes a system needs for the rest.

Rounds that do not fit (`lean.py`, `value.py`; probes with `reread`, the exploration's lasting legs): a probe whose
share takes longer to read than the age prices may reach leaves out, round by round, the markets least likely to give
a profitable trade (ranked by what pairs inside the system, last known margins times trade volume; nothing pairing,
e.g. fuel only, last), reads the longest-unread one along once it is 4 ages old, and reads never-read ones always.

`CacheReader.first_read(system)` says whether every marketplace is priced and every shipyard read with ship prices;
`scouting_view` (HQ `GET /systems/{s}/scouting`) shows it with each probe's share and its re-cut `target`.

Failure handling: a probe tolerates failed trips and reads (the sub-actors have already retried): it skips that
market for this round and goes on with the next, and fails only after MAX_FAILURES_IN_ROW failures without a
successful read in between. ScoutMarkets then restarts it, a fresh `ScoutProbeState` for the same ship and rotation,
after `restart_backoff` (1 min, 2, 4, ... 1 h; `restart_at`, a timer through `busy_until`). Meanwhile the parent
claims that ship (its `claims()` are the ships waiting for a restart), so nothing else takes it, and the lease passes
to the new probe when it is spawned. After `max_restarts` restarts in a row without a successful read in between, or
if another actor holds the ship when the probe fails, the ship is given up (`failed`, with the reason in
`problems`). A probe cancelled on its own is not restarted (`cancelled`). When no probe is left running or waiting
for a restart, the parent is DONE, or FAILED if every probe was given up. ScoutMarkets never re-assigns: a probe
bought later is not used, and a given-up probe's markets stay unwatched (the scout job's balanced probes re-cut).

The `scout` job (`scout_job`, for the dispatcher) runs single balanced probes instead, without a parent; see its
docstring.

Both run at BACKGROUND priority: each refresh is one request that waits behind income and movement requests.

Errands (`errand.py`): a client may want a market fresh by a set time (`actors/timed_reads/`). A probe sent after one
goes there at MOVEMENT priority (leaving out reads on the way), holds until HQ's timed read is made, and resumes.
"""
from actors.scout.assign import DEFAULT_REFRESH, MAX_FAILURES_IN_ROW, assign_markets
from actors.scout.errand import priority as errand_priority
from actors.scout.job import is_probe, scout_job
from actors.scout.markets import ScoutMarkets
from actors.scout.markets_state import ScoutMarketsState, ScoutPhase, restart_backoff
from actors.scout.peers import all_scouting_probes, covered_markets, scouting_probes, system_shares
from actors.scout.probe import ScoutProbe
from actors.scout.probe_state import ScoutProbeState
from actors.scout.shares import Seat, balanced_shares
from actors.scout.split import rotation_cost, split_tour, tour
from actors.scout.view import ProbeView, ScoutingView, scouting_view
from actors.scout.worth import FUEL_GOODS, has_route, idle_markets, probe_need, read_through, worth_coords

__all__ = [
    "DEFAULT_REFRESH", "FUEL_GOODS", "MAX_FAILURES_IN_ROW", "ProbeView", "ScoutMarkets", "ScoutMarketsState",
    "ScoutPhase", "ScoutProbe", "ScoutProbeState", "ScoutingView", "Seat", "all_scouting_probes", "assign_markets",
    "balanced_shares", "covered_markets", "errand_priority", "has_route", "idle_markets", "is_probe", "probe_need",
    "read_through", "restart_backoff",
    "rotation_cost", "scout_job", "scouting_probes", "scouting_view", "split_tour", "system_shares", "tour",
    "worth_coords",
]
