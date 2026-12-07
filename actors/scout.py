"""
Price scouting: park probes at marketplaces and re-read their markets, so that prices (`tradeGoods`, visible only
while one of our ships is at the market) land in the cache.

Two actors:

- `ScoutProbe` (`ScoutProbeState`): one ship, an ordered list of markets (its rotation). For each market in turn it
  flies there (`Call(TravelState(dock=False))`; probes have no fuel tank, which TravelTo handles) and reads the market
  (`Call(FetchMarketState(max_age=None))`: always the server's current answer, which the fetch actor hands to
  `StepContext.cache` if there is one; with no cache the read simply happens). A pass over all its markets is a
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
import math
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from actors.fetch import FetchMarketState, FetchShipsState, FetchWaypointsState
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.travel import STATIC_MAX_AGE, TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.systems.waypoint import Waypoint
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, ChildFailed, Status, finished_sub, newly_finished_children, running_children

DEFAULT_REFRESH = timedelta(minutes=15)
MAX_FAILURES_IN_ROW = 5  # failed trips or reads without a successful read in between before a probe gives up
RESTART_BACKOFF = timedelta(minutes=1)  # ScoutMarkets restarts a failed probe after 1 min, then 2, 4, ...
MAX_RESTART_BACKOFF = timedelta(hours=1)


class ScoutError(Exception):
    """A scouting order that cannot work (unknown ship or market, a probe that keeps failing). Permanent."""


# --- assignment (pure) -------------------------------------------------------------------------------------------

def _is_marketplace(waypoint: Waypoint) -> bool:
    return any(t.symbol == "MARKETPLACE" for t in waypoint.traits or [])


def _distance(coords: dict[str, tuple[int, int]], a: str, b: str) -> float:
    (ax, ay), (bx, by) = coords[a], coords[b]
    return math.hypot(ax - bx, ay - by)


def _tour(start: str, others: list[str], coords: dict[str, tuple[int, int]]) -> list[str]:
    """Nearest-neighbour order from `start` through `others` (ties by symbol)."""
    tour, left = [start], set(others)
    while left:
        nearest = min(left, key=lambda m: (_distance(coords, tour[-1], m), m))
        tour.append(nearest)
        left.remove(nearest)
    return tour


def assign_markets(positions: dict[str, str], markets: list[str],
                   coords: dict[str, tuple[int, int]]) -> dict[str, list[str]]:
    """
    Give each probe (ship -> the waypoint it is at or flying to) an ordered rotation of markets; every market goes to
    exactly one probe. Probes left without a market are not in the result. Deterministic.
    """
    markets = sorted(set(markets))
    pairs = sorted((_distance(coords, where, m), ship, m) for ship, where in positions.items() for m in markets)
    seeds: dict[str, str] = {}  # ship -> its first market
    for _, ship, market in pairs:
        if len(seeds) == min(len(positions), len(markets)):
            break
        if ship not in seeds and market not in seeds.values():
            seeds[ship] = market
    clusters: dict[str, list[str]] = {ship: [] for ship in seeds}
    for market in markets:
        if market in seeds.values():
            continue
        ship = min(seeds, key=lambda s: (_distance(coords, seeds[s], market), seeds[s]))
        clusters[ship].append(market)
    return {ship: _tour(seeds[ship], clusters[ship], coords) for ship in sorted(seeds)}


# --- one probe ---------------------------------------------------------------------------------------------------

class ProbePhase(StrEnum):
    TRAVEL = "TRAVEL"  # fly to the current market (with no markets: fetch the system's waypoints instead)
    DISCOVERED = "DISCOVERED"  # the waypoints are in the cache: done
    ARRIVED = "ARRIVED"  # read the trip's outcome
    READ = "READ"  # read the market
    READ_DONE = "READ_DONE"  # take the read, move on, wait for the next round


class ScoutProbeState(BaseState):
    kind: Literal["scout_probe"] = "scout_probe"
    phase: ProbePhase = ProbePhase.TRAVEL

    ship: str
    system: str
    markets: list[str]  # the rotation, visited in this order; empty: discover the system's markets (scout job)
    refresh: timedelta = DEFAULT_REFRESH  # a round starts at most this often
    max_rounds: int | None = None  # stop after this many rounds; None: run until cancelled

    cursor: int = 0  # index of the current market
    round_started: datetime | None = None  # when the current round began
    rounds: int = 0  # rounds completed
    reads: int = 0  # successful market reads
    arrived: bool = False  # at the market (single-market probes skip the trip after that)
    failures_in_row: int = 0  # failed trips or reads since the last successful read
    # The latest outcome, overwritten each time (no history on the state; prices go to the cache).
    last_market: str | None = None
    last_read_at: datetime | None = None
    last_goods_priced: int | None = None  # trade goods in the last read (0: no prices seen, e.g. not there yet)
    last_problem: str | None = None

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}


def _market(s: ScoutProbeState) -> str:
    return s.markets[s.cursor]


def _begin(s: ScoutProbeState, ctx: StepContext) -> None:
    if s.round_started is None:
        s.round_started = ctx.clock.now()


def _move_on(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    """Done with the current market (read or skipped): next market, or end the round and wait for the next one."""
    s.cursor += 1
    if s.cursor < len(s.markets):
        return ProbePhase.TRAVEL
    s.cursor = 0
    s.rounds += 1
    if s.max_rounds is not None and s.rounds >= s.max_rounds:
        return None
    s.round_started = max(ctx.clock.now(), s.round_started + s.refresh)
    if s.round_started > ctx.clock.now():
        s.busy_until = s.round_started
    return ProbePhase.READ if len(s.markets) == 1 and s.arrived else ProbePhase.TRAVEL


def _failed(s: ScoutProbeState, ctx: StepContext, what: str, child: BaseState) -> Outcome:
    s.failures_in_row += 1
    s.last_problem = f"{what} {_market(s)} failed: {child.last_error}"
    if s.failures_in_row >= MAX_FAILURES_IN_ROW:
        raise ScoutError(f"{s.failures_in_row} failures in a row, last: {s.last_problem}")
    s.arrived = False
    return _move_on(s, ctx)


async def travel(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    if not s.markets:  # a discovery job: fill the cache with the system's waypoints, so the scout job can plan
        return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=ProbePhase.DISCOVERED)
    _begin(s, ctx)
    return Call(TravelState(ship=s.ship, dest=_market(s), dock=False), then=ProbePhase.ARRIVED)


async def discovered(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    reader = getattr(ctx.cache, "reader", None)
    # Fail rather than finish when the scout job still could not plan: it would hand out discovery again at once.
    if reader is None or reader.waypoints(s.system) is None:
        raise ScoutError(f"the waypoints of {s.system} did not reach the cache")
    if not any(_is_marketplace(w) for w in waypoints):
        raise ScoutError(f"{s.system} has no marketplace")
    return None


async def arrived(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    trip = finished_sub(s, TravelState, allow_failed=True)
    if trip.status is Status.FAILED:
        return _failed(s, ctx, "trip to", trip)
    s.arrived = True
    return ProbePhase.READ


async def read(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    _begin(s, ctx)
    return Call(FetchMarketState(system=s.system, waypoint=_market(s), max_age=None), then=ProbePhase.READ_DONE)


async def read_done(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState, allow_failed=True)
    if fetched.status is Status.FAILED:
        return _failed(s, ctx, "read of", fetched)
    s.reads += 1
    s.failures_in_row = 0
    s.last_market, s.last_read_at = fetched.waypoint, fetched.fetched_at
    s.last_goods_priced = len(fetched.result.tradeGoods or [])
    return _move_on(s, ctx)


class ScoutProbe(Actor[ScoutProbeState]):
    """Steps only `Call` sub-actors (TravelTo reconciles itself), so there is nothing to reconcile here."""
    State = ScoutProbeState
    steps = {
        ProbePhase.TRAVEL: travel,
        ProbePhase.DISCOVERED: discovered,
        ProbePhase.ARRIVED: arrived,
        ProbePhase.READ: read,
        ProbePhase.READ_DONE: read_done,
    }
    priority = Priority.BACKGROUND

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ScoutError) or is_permanent_error(error)


# --- several probes ----------------------------------------------------------------------------------------------

def restart_backoff(restarts: int) -> timedelta:
    """How long ScoutMarkets waits before restarting a probe that has been restarted `restarts` times in a row."""
    return min(MAX_RESTART_BACKOFF, RESTART_BACKOFF * 2 ** restarts)


class ScoutPhase(StrEnum):
    SHIPS = "SHIPS"  # fetch our ships
    WAYPOINTS = "WAYPOINTS"  # read their positions, fetch the waypoints
    ASSIGN = "ASSIGN"  # read them, assign markets, spawn the probes
    COLLECT = "COLLECT"  # a probe finished, or a restart is due: restart failed probes; done when none is left


class ScoutMarketsState(BaseState):
    kind: Literal["scout_markets"] = "scout_markets"
    phase: ScoutPhase = ScoutPhase.SHIPS

    system: str
    ships: list[str]  # the probes (any ship works; probes need no fuel)
    markets: list[str] | None = None  # markets to watch; None: every marketplace of the system
    refresh: timedelta = DEFAULT_REFRESH
    max_rounds: int | None = None  # passed to every probe; None: run until cancelled
    max_restarts: int = 3  # restarts of one probe in a row (without a successful read in between) before giving up

    positions: dict[str, str] = {}  # ship -> waypoint it is at (or flying to)
    assignment: dict[str, list[str]] = {}  # ship -> its rotation
    idle: list[str] = []  # probes left without a market
    restarts: dict[str, int] = {}  # ship -> restarts of its probe in a row
    restart_at: dict[str, datetime] = {}  # ship -> when its failed probe is restarted (the parent holds the ship)
    failed: list[str] = []  # ships given up: their probe failed after max_restarts, or the ship was taken meanwhile
    cancelled: list[str] = []  # ships whose probe was cancelled on its own (not restarted)
    problems: dict[str, str] = {}  # ship -> why its probe last failed

    def claims(self) -> set[str]:
        # Until the probes are spawned: every ship. Then the probes hold their own ships; the parent holds only the
        # ships of failed probes waiting for their restart, so nothing else takes them meanwhile.
        if self.phase is ScoutPhase.COLLECT:
            return {ship_lease(ship) for ship in self.restart_at}
        return {ship_lease(ship) for ship in self.ships}


async def fetch_ships(s: ScoutMarketsState, ctx: StepContext) -> Outcome:
    return Call(FetchShipsState(), then=ScoutPhase.WAYPOINTS)


async def fetch_waypoints(s: ScoutMarketsState, ctx: StepContext) -> Outcome:
    ships = {ship.symbol: ship for ship in finished_sub(s, FetchShipsState).result}
    for symbol in s.ships:
        ship = ships.get(symbol)
        if ship is None:
            raise ScoutError(f"no ship {symbol}")
        if ship.nav.systemSymbol != s.system:
            raise ScoutError(f"{symbol} is in {ship.nav.systemSymbol}, not {s.system}; ScoutMarkets does not jump")
        nav = ship.nav
        s.positions[symbol] = nav.route.destination.symbol if nav.status == "IN_TRANSIT" else nav.waypointSymbol
    return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=ScoutPhase.ASSIGN)


def _probe(s: ScoutMarketsState, ship: str) -> ScoutProbeState:
    return ScoutProbeState(ship=ship, system=s.system, markets=s.assignment[ship], refresh=s.refresh,
                           max_rounds=s.max_rounds)


async def assign(s: ScoutMarketsState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    coords = {w.symbol: (w.x, w.y) for w in waypoints}
    marketplaces = {w.symbol for w in waypoints if _is_marketplace(w)}
    markets = sorted(marketplaces) if s.markets is None else s.markets
    unknown = sorted(set(markets) - marketplaces)
    if unknown:
        raise ScoutError(f"not marketplaces of {s.system}: {unknown}")
    lost = sorted(ship for ship, where in s.positions.items() if where not in coords)
    if lost:
        raise ScoutError(f"probes at unknown waypoints: {lost}")
    s.assignment = assign_markets(s.positions, markets, coords)
    s.idle = sorted(set(s.ships) - set(s.assignment))
    if not s.assignment:
        return None  # nothing to watch
    return Spawn([_probe(s, ship) for ship in s.assignment], then=ScoutPhase.COLLECT, wait="any")


async def collect(s: ScoutMarketsState, ctx: StepContext) -> Outcome:
    now = ctx.clock.now()
    for probe in newly_finished_children(s, ScoutProbeState, allow_failed=True):
        ship = probe.ship
        if probe.status is Status.DONE:  # max_rounds reached
            continue
        if probe.status is Status.CANCELLED:
            s.cancelled.append(ship)
            continue
        s.problems[ship] = probe.last_error or "failed"
        if probe.reads:
            s.restarts[ship] = 0  # it worked for a while: a new run of failures
        if s.restarts.get(ship, 0) >= s.max_restarts:
            s.failed.append(ship)
        elif ctx.supervisor.leases.conflicts(s.actor_id, s.parent_id, {ship_lease(ship)}):
            s.failed.append(ship)  # taken by another actor since the probe failed
            s.problems[ship] += "; the ship was taken by another actor"
        else:
            s.restart_at[ship] = now + restart_backoff(s.restarts.get(ship, 0))
    due = sorted(ship for ship, when in s.restart_at.items() if when <= now)
    for ship in due:
        del s.restart_at[ship]
        s.restarts[ship] = s.restarts.get(ship, 0) + 1
    if s.restart_at:
        s.busy_until = min(s.restart_at.values())
    if due:  # the new probes join the running ones; the parent's lease on their ships passes to them
        return Spawn([_probe(s, ship) for ship in due], then=ScoutPhase.COLLECT, wait="any")
    if running_children(s) or s.restart_at:
        return ScoutPhase.COLLECT
    if len(s.failed) == len(s.assignment):
        raise ChildFailed("every probe failed: " + "; ".join(f"{ship}: {s.problems[ship]}" for ship in s.failed))
    return None


async def reconcile_scout(s: ScoutMarketsState, ctx: StepContext) -> None:
    """A reconcile clears `busy_until`; a parent waiting to restart probes sets it again."""
    if s.phase is ScoutPhase.COLLECT and s.restart_at:
        s.busy_until = min(s.restart_at.values())


class ScoutMarkets(Actor[ScoutMarketsState]):
    """Steps only read (through fetch sub-actors) and spawn; reconcile only restores the restart timer."""
    State = ScoutMarketsState
    steps = {
        ScoutPhase.SHIPS: fetch_ships,
        ScoutPhase.WAYPOINTS: fetch_waypoints,
        ScoutPhase.ASSIGN: assign,
        ScoutPhase.COLLECT: collect,
    }
    priority = Priority.BACKGROUND
    reconcile = staticmethod(reconcile_scout)

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ScoutError) or is_permanent_error(error)


# --- the `scout` job (actors/jobs.py) ------------------------------------------------------------------------------

def is_probe(ship: ShipInfo) -> bool:
    """Ships the scout job takes: no fuel tank (probes) or registered as SATELLITE."""
    return ship.fuel_capacity == 0 or ship.role == "SATELLITE"


def covered_markets(actors: list[BaseState], system: str) -> tuple[set[str], bool]:
    """
    Markets of `system` that running actors already scout: the rotations of running ScoutProbes, and of the
    probes a ScoutMarkets is about to restart. Also whether a probe is discovering the system's markets.
    """
    covered: set[str] = set()
    discovering = False
    for actor in actors:
        if actor.finished:
            continue
        if isinstance(actor, ScoutProbeState) and actor.system == system:
            covered.update(actor.markets)
            discovering = discovering or not actor.markets
        elif isinstance(actor, ScoutMarketsState) and actor.system == system:
            for ship in actor.restart_at:
                covered.update(actor.assignment.get(ship, []))
    return covered, discovering


def scout_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> ScoutProbeState | None:
    """
    Scout markets with a probe until cancelled. Params (all optional): `system` (default and only allowed value: the
    ship's own; probes do not jump), `markets` (allow-list of market symbols), `refresh` (seconds, default 900).

    Takes only probes (`is_probe`). Markets come from the cached waypoint list of the system; when the cache has
    none yet, the first probe gets a discovery job (fetch the waypoints into the cache, then DONE) and the others
    decline until it is done. Coordination without a shared parent: markets already in the rotation of a running
    scout probe (`covered_markets`) are left out, and the uncovered ones are split between this ship and the other
    idle probes of the system (`JobContext.idle_ships`) with `assign_markets`; this ship takes its share. The next
    idle probe then sees this one's markets covered and takes the rest. Declines without a cache, in another system,
    when every market is covered, and when this ship's share is empty (more probes than uncovered markets).
    """
    if not is_probe(ship):
        return None
    system = params.get("system") or ship.system
    reader = context.reader
    if system != ship.system or reader is None or not hasattr(reader, "waypoints"):
        return None
    refresh = timedelta(seconds=params["refresh"]) if params.get("refresh") else DEFAULT_REFRESH
    covered, discovering = covered_markets(context.running(), system)
    known = reader.waypoints(system)
    if known is None:  # no complete waypoint list cached: find the markets first, with one probe
        return None if discovering else ScoutProbeState(ship=ship.symbol, system=system, markets=[], refresh=refresh)
    coords = {w.symbol: (w.x, w.y) for w in known.value}
    markets = [w.symbol for w in known.value if _is_marketplace(w)]
    if params.get("markets"):
        markets = [m for m in markets if m in set(params["markets"])]
    uncovered = [m for m in markets if m not in covered]
    if not uncovered or ship.waypoint not in coords:
        return None
    positions = {other.symbol: other.waypoint for other in context.idle_ships.values()
                 if is_probe(other) and other.system == system and other.waypoint in coords}
    positions[ship.symbol] = ship.waypoint
    rotation = assign_markets(positions, uncovered, coords).get(ship.symbol)
    if not rotation:
        return None
    return ScoutProbeState(ship=ship.symbol, system=system, markets=rotation, refresh=refresh)


JOBS.register("scout", scout_job, "keep market prices fresh with probes, each taking markets no running probe "
                                  "covers (params: system, markets, refresh)", wants_context=True)
