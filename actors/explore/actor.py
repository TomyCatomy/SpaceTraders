"""The Explore actor and its steps."""
from datetime import timedelta

from actors.explore.absorb import absorb
from actors.explore.decide import decide
from actors.explore.inherit import inherit
from actors.explore.mapping import (
    MAP_BATCH,
    count_markets,
    next_read,
    recheck,
    saw_gate,
    saw_neighbour,
    saw_recheck,
    saw_waypoints,
    unmapped,
)
from actors.explore.state import ExploreError, ExplorePhase, ExploreState, ProbeRec, Step, SystemRec
from actors.fetch import FetchAgentState, FetchShipsState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.state import BaseState, finished_sub, running_children

CREDITS_MAX_AGE = timedelta(minutes=5)  #: how stale the credits may be when deciding (purchases keep the cache current)


async def fetch_ships(s: ExploreState, ctx: StepContext) -> Outcome:
    if getattr(ctx.cache, "reader", None) is None:
        raise ExploreError("exploring needs a cache with a reader")
    await inherit(s, ctx)
    return Call(FetchShipsState(), then=ExplorePhase.SAW_SHIPS)


async def saw_ships(s: ExploreState, ctx: StepContext) -> Outcome:
    ships = {ship.symbol: ship for ship in finished_sub(s, FetchShipsState).result}
    for symbol in [p for p in s.probes if p not in s.fleet]:  # the seed probes, and ones added since
        if symbol not in ships and s.inherited:
            s.probes.remove(symbol)
            continue
        if symbol not in ships:
            raise ExploreError(f"no ship {symbol}")
        nav = ships[symbol].nav
        system = nav.route.destination.systemSymbol if nav.status == "IN_TRANSIT" else nav.systemSymbol
        _start(s, symbol, system)
    return next_read(s, ctx)


def _start(s: ExploreState, ship: str, system: str) -> None:
    """A probe we start with: the first in a system claims it and stays; the others go on from there."""
    if system not in s.systems:
        s.systems[system] = SystemRec(system=system, claimed_by=ship, depth=0, reached=True)
        s.to_map.append(system)
    first = s.systems[system].claimed_by == ship  # also one read again where it had claimed (`absorb._recover`)
    s.fleet[ship] = ProbeRec(ship=ship, system=system, role="stay" if first else "onward", step=Step.ARRIVED)


async def plan(s: ExploreState, ctx: StepContext) -> Outcome:
    await inherit(s, ctx)
    absorb(s, ctx)
    recheck(s, ctx.clock.now())
    if any(probe not in s.fleet for probe in s.probes):  # probes added while running: read where they are
        s.busy_until = ctx.clock.now()
        return ExplorePhase.SHIPS
    if unmapped(s) and s.map_reads < MAP_BATCH:  # newly reached systems: their gates first, to know the frontier
        return next_read(s, ctx)
    return Call(FetchAgentState(max_age=CREDITS_MAX_AGE), then=ExplorePhase.SAW_CREDITS)


async def saw_credits(s: ExploreState, ctx: StepContext) -> Outcome:
    s.credits = finished_sub(s, FetchAgentState).result.credits
    if absorb(s, ctx):  # something finished since the plan began: take it and plan again
        s.busy_until = ctx.clock.now()
        return ExplorePhase.PLAN
    s.rechecked, s.map_reads = False, 0
    count_markets(s, ctx.cache.reader)
    new = await decide(s, ctx, ctx.cache.reader)
    if new:
        return _spawn(s, ctx, new)
    return _wait(s, ctx)


def _spawn(s: ExploreState, ctx: StepContext, new: list[BaseState]) -> Outcome:
    # decide again then, though no child (a leg for good) has finished; at once while there is more to map
    s.busy_until = ctx.clock.now() + (timedelta() if unmapped(s) else s.poll)
    return Spawn(new, then=ExplorePhase.PLAN, wait="any")


def _wait(s: ExploreState, ctx: StepContext) -> Outcome:
    """Plan again when a child finishes or after `poll`; DONE when nothing runs and nothing waits."""
    if unmapped(s):
        s.busy_until = ctx.clock.now()
        return ExplorePhase.PLAN
    waiting = running_children(s) or any(p.step in (Step.ARRIVED, Step.READY) for p in s.fleet.values())
    # parked probes (spare now) stay ours and may be wanted later
    waiting = waiting or (s.keep_scouting and any(p.step is Step.SETTLED for p in s.fleet.values()))
    if not waiting:
        return None
    s.busy_until = ctx.clock.now() + s.poll
    return ExplorePhase.PLAN


class Explore(Actor[ExploreState]):
    """Steps only read (through fetch sub-actors) and spawn legs, trips and orders."""
    State = ExploreState
    steps = {
        ExplorePhase.SHIPS: fetch_ships,
        ExplorePhase.SAW_SHIPS: saw_ships,
        ExplorePhase.SAW_WAYPOINTS: saw_waypoints,
        ExplorePhase.SAW_RECHECK: saw_recheck,
        ExplorePhase.SAW_GATE: saw_gate,
        ExplorePhase.SAW_NEIGHBOUR: saw_neighbour,
        ExplorePhase.PLAN: plan,
        ExplorePhase.SAW_CREDITS: saw_credits,
    }
    priority = Priority.AHEAD  # one request at a time, and every probe waits for its decisions

    @staticmethod
    async def reconcile(s: ExploreState, ctx: StepContext) -> None:
        """Nothing to read back. After a load or a failed step no timer is left: plan again at once, rather than
        only when a child finishes."""
        s.busy_until, s.looked = ctx.clock.now(), False

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ExploreError) or is_permanent_error(error)
