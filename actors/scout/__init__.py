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
  reach the cache as well. A pass over all its markets is a
  round; a round starts at most once per `refresh`, so a probe parked at one market reads it once per `refresh`
  (one request, waited out with `busy_until`, no polling) and a probe rotating through a cluster never re-reads a
  market sooner than that. With a single market the probe does not travel again after its first arrival. It runs
  until cancelled, or for `max_rounds` rounds (for tests and one-off reads). With no markets it is a discovery job
  of the `scout` job: it fetches the system's waypoints into the cache and is DONE.

- `ScoutMarkets` (`ScoutMarketsState`): a system and a set of probes. It reads the ships (positions) and the
  system's waypoints (traits name the marketplaces; cached up to STATIC_MAX_AGE), assigns markets to probes
  (`assign_markets`, below) and `Spawn`s one `ScoutProbe` per probe that got markets, waiting for any of them
  (`wait="any"`), so it wakes whenever one finishes and restarts failed ones while the others run. It runs until
  cancelled (or, with `max_rounds`, until every probe is done or given up).

Assignment (`assign_markets`, pure): if there are at least as many probes as markets, every market gets its own
probe (closest pairs first) and the spare probes stay idle and unleased. With fewer probes, the markets are split into
one cluster per probe: each probe takes the closest still-free market as its seed (closest pairs first), every other
market joins the nearest seed, and each cluster is ordered as a nearest-neighbour tour from its seed. Trade-offs:
geometric clusters keep travel short (probes are slow), but can be unbalanced: an outlying market can take a probe of
its own while a dense cluster shares one, and a market in a cluster of n is seen about once per round (n reads plus
the tour's flight time, at least `refresh`), so its prices are older. Weighting markets by how many goods they trade
would need every market read first (one request each); give `markets` explicitly to watch only the ones that matter.

Failure handling: a probe tolerates failed trips and reads (the sub-actors have already retried): it skips that
market for this round and goes on with the next, and fails only after MAX_FAILURES_IN_ROW failures without a
successful read in between. ScoutMarkets then restarts it, a fresh `ScoutProbeState` for the same ship and rotation,
after `restart_backoff` (1 min, 2, 4, ... 1 h; `restart_at`, a timer through `busy_until`). Meanwhile the parent
claims that ship (its `claims()` are the ships waiting for a restart), so nothing else takes it, and the lease passes
to the new probe when it is spawned. After `max_restarts` restarts in a row without a successful read in between, or
if another actor holds the ship when the probe fails, the ship is given up (`failed`, with the reason in
`problems`). A probe cancelled on its own is not restarted (`cancelled`). When no probe is left running or waiting
for a restart, the parent is DONE, or FAILED if every probe was given up. Probes are never re-assigned: a probe
bought later is not used, and a given-up probe's markets stay unwatched (see the roadmap).

The `scout` job (`scout_job`, for the dispatcher) runs single probes instead, without a parent; see its docstring.

Both run at BACKGROUND priority: each refresh is one request that waits behind income and movement requests.
"""
from actors.scout.assign import MAX_FAILURES_IN_ROW, assign_markets
from actors.scout.job import scout_job
from actors.scout.markets import ScoutMarkets
from actors.scout.markets_state import ScoutMarketsState, ScoutPhase, restart_backoff
from actors.scout.peers import covered_markets, system_shares
from actors.scout.probe import ScoutProbe
from actors.scout.probe_state import ScoutProbeState
from actors.scout.shares import Seat, balanced_shares
from actors.scout.split import rotation_cost, split_tour, tour
from actors.scout.view import ProbeView, ScoutingView, scouting_view

__all__ = [
    "MAX_FAILURES_IN_ROW", "ProbeView", "ScoutMarkets", "ScoutMarketsState", "ScoutPhase", "ScoutProbe",
    "ScoutProbeState", "ScoutingView", "Seat", "assign_markets", "balanced_shares", "covered_markets",
    "restart_backoff", "rotation_cost", "scout_job", "scouting_view", "split_tour", "system_shares", "tour",
]
