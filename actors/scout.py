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
  until cancelled, or for `max_rounds` rounds (for tests and one-off reads).

- `ScoutMarkets` (`ScoutMarketsState`): a system and a set of probes. It reads the ships (positions) and the
  system's waypoints (traits name the marketplaces; cached up to STATIC_MAX_AGE), assigns markets to probes
  (`assign_markets`, below) and `Spawn`s one `ScoutProbe` per probe that got markets. It then waits for them (for
  ever, unless `max_rounds` is set) and records which ones failed.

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
successful read in between. A `Spawn`ed parent sees its children only when all have finished, so it cannot restart a
failed probe while the others run; instead the parent holds no lease once it has spawned, so a failed probe's ship is
free at once and can be given a new `ScoutProbeState`. When all probes have finished the parent lists the failed
ones in `failed` and is DONE, or FAILED if every probe failed.

Both run at BACKGROUND priority: each refresh is one request that waits behind income and movement requests.
"""
import math
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

from actors.fetch import FetchMarketState, FetchShipsState, FetchWaypointsState
from actors.travel import STATIC_MAX_AGE, TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, ChildFailed, Status, finished_children, finished_sub

DEFAULT_REFRESH = timedelta(minutes=15)
MAX_FAILURES_IN_ROW = 5  # failed trips or reads without a successful read in between before a probe gives up


class ScoutError(Exception):
    """A scouting order that cannot work (unknown ship or market, a probe that keeps failing). Permanent."""


# --- assignment (pure) -------------------------------------------------------------------------------------------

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
    TRAVEL = "TRAVEL"  # fly to the current market
    ARRIVED = "ARRIVED"  # read the trip's outcome
    READ = "READ"  # read the market
    READ_DONE = "READ_DONE"  # take the read, move on, wait for the next round


class ScoutProbeState(BaseState):
    kind: Literal["scout_probe"] = "scout_probe"
    phase: ProbePhase = ProbePhase.TRAVEL

    ship: str
    system: str
    markets: list[str]  # the rotation, visited in this order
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
    _begin(s, ctx)
    return Call(TravelState(ship=s.ship, dest=_market(s), dock=False), then=ProbePhase.ARRIVED)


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
        ProbePhase.ARRIVED: arrived,
        ProbePhase.READ: read,
        ProbePhase.READ_DONE: read_done,
    }
    priority = Priority.BACKGROUND

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ScoutError) or is_permanent_error(error)


# --- several probes ----------------------------------------------------------------------------------------------

class ScoutPhase(StrEnum):
    SHIPS = "SHIPS"  # fetch our ships
    WAYPOINTS = "WAYPOINTS"  # read their positions, fetch the waypoints
    ASSIGN = "ASSIGN"  # read them, assign markets, spawn the probes
    COLLECT = "COLLECT"  # every probe has finished


class ScoutMarketsState(BaseState):
    kind: Literal["scout_markets"] = "scout_markets"
    phase: ScoutPhase = ScoutPhase.SHIPS

    system: str
    ships: list[str]  # the probes (any ship works; probes need no fuel)
    markets: list[str] | None = None  # markets to watch; None: every marketplace of the system
    refresh: timedelta = DEFAULT_REFRESH
    max_rounds: int | None = None  # passed to every probe; None: run until cancelled

    positions: dict[str, str] = {}  # ship -> waypoint it is at (or flying to)
    assignment: dict[str, list[str]] = {}  # ship -> its rotation
    idle: list[str] = []  # probes left without a market
    failed: list[str] = []  # probes whose ScoutProbe failed (known once all have finished)

    def claims(self) -> set[str]:
        # Held only until the probes are spawned; they then hold their own ship, and a failed probe's ship is free.
        if self.phase is ScoutPhase.COLLECT:
            return set()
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


async def assign(s: ScoutMarketsState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    coords = {w.symbol: (w.x, w.y) for w in waypoints}
    marketplaces = {w.symbol for w in waypoints if any(t.symbol == "MARKETPLACE" for t in w.traits or [])}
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
    probes = [ScoutProbeState(ship=ship, system=s.system, markets=rotation, refresh=s.refresh,
                              max_rounds=s.max_rounds) for ship, rotation in s.assignment.items()]
    return Spawn(probes, then=ScoutPhase.COLLECT)


async def collect(s: ScoutMarketsState, ctx: StepContext) -> Outcome:
    probes = finished_children(s, ScoutProbeState, allow_failed=True)
    s.failed = [p.ship for p in probes if p.status is Status.FAILED]
    if len(s.failed) == len(probes):
        raise ChildFailed("every probe failed: " + "; ".join(f"{p.ship}: {p.last_error}" for p in probes))
    return None


class ScoutMarkets(Actor[ScoutMarketsState]):
    """Steps only read (through fetch sub-actors) and spawn; nothing to reconcile."""
    State = ScoutMarketsState
    steps = {
        ScoutPhase.SHIPS: fetch_ships,
        ScoutPhase.WAYPOINTS: fetch_waypoints,
        ScoutPhase.ASSIGN: assign,
        ScoutPhase.COLLECT: collect,
    }
    priority = Priority.BACKGROUND

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ScoutError) or is_permanent_error(error)
