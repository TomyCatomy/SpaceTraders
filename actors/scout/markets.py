"""ScoutMarkets: one ScoutProbe per probe, restarted with backoff when it fails."""
from datetime import datetime

from actors.fetch import FetchShipsState, FetchWaypointsState
from actors.scout.assign import ScoutError, _is_marketplace, _is_shipyard, assign_markets
from actors.scout.markets_state import ScoutMarketsState, ScoutPhase, restart_backoff
from actors.scout.probe_state import ScoutProbeState
from actors.travel import STATIC_MAX_AGE
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.leases import ship_lease
from runtime.state import ChildFailed, Status, finished_sub, newly_finished_children, running_children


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
    rotation = s.assignment[ship]
    return ScoutProbeState(ship=ship, system=s.system, markets=rotation, refresh=s.refresh, max_rounds=s.max_rounds,
                           shipyards=[m for m in rotation if m in s.shipyards])


async def assign(s: ScoutMarketsState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    coords = {w.symbol: (w.x, w.y) for w in waypoints}
    markets = _checked_markets(s, {w.symbol for w in waypoints if _is_marketplace(w)}, coords)
    s.assignment = assign_markets(s.positions, markets, coords)
    s.shipyards = sorted(w.symbol for w in waypoints if _is_shipyard(w) and w.symbol in markets)
    s.idle = sorted(set(s.ships) - set(s.assignment))
    if not s.assignment:
        return None  # nothing to watch
    return Spawn([_probe(s, ship) for ship in s.assignment], then=ScoutPhase.COLLECT, wait="any")


def _checked_markets(s: ScoutMarketsState, marketplaces: set[str], coords: dict[str, tuple[int, int]]) -> list[str]:
    """The markets to scout (all marketplaces by default); every one a marketplace, every probe on the map."""
    markets = sorted(marketplaces) if s.markets is None else s.markets
    unknown = sorted(set(markets) - marketplaces)
    if unknown:
        raise ScoutError(f"not marketplaces of {s.system}: {unknown}")
    lost = sorted(ship for ship, where in s.positions.items() if where not in coords)
    if lost:
        raise ScoutError(f"probes at unknown waypoints: {lost}")
    return markets


async def collect(s: ScoutMarketsState, ctx: StepContext) -> Outcome:
    now = ctx.clock.now()
    for probe in newly_finished_children(s, ScoutProbeState, allow_failed=True):
        _probe_ended(s, ctx, probe, now)
    due = _due_restarts(s, now)
    if due:  # the new probes join the running ones; the parent's lease on their ships passes to them
        return Spawn([_probe(s, ship) for ship in due], then=ScoutPhase.COLLECT, wait="any")
    if running_children(s) or s.restart_at:
        return ScoutPhase.COLLECT
    if len(s.failed) == len(s.assignment):
        raise ChildFailed("every probe failed: " + "; ".join(f"{ship}: {s.problems[ship]}" for ship in s.failed))
    return None


def _probe_ended(s: ScoutMarketsState, ctx: StepContext, probe: ScoutProbeState, now: datetime) -> None:
    """DONE (max_rounds reached) is the end; a cancelled probe is not restarted; a failed one is, with backoff."""
    if probe.status is Status.CANCELLED:
        s.cancelled.append(probe.ship)
    elif probe.status is not Status.DONE:
        _probe_failed(s, ctx, probe, now)


def _probe_failed(s: ScoutMarketsState, ctx: StepContext, probe: ScoutProbeState, now: datetime) -> None:
    ship = probe.ship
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


def _due_restarts(s: ScoutMarketsState, now: datetime) -> list[str]:
    """The probes to restart now; `busy_until` is set to the next restart after them."""
    due = sorted(ship for ship, when in s.restart_at.items() if when <= now)
    for ship in due:
        del s.restart_at[ship]
        s.restarts[ship] = s.restarts.get(ship, 0) + 1
    if s.restart_at:
        s.busy_until = min(s.restart_at.values())
    return due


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
