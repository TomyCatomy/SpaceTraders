"""
The probes scouting a system, and their shares of it. Balanced probes (the scout job's) do not hand markets to each
other: every one of them, and the scout job for a newcomer, computes the same pure function of the live probe states
and the cached waypoints (`system_shares`), and each takes its own piece. So the split follows the probes as they
come and go, and nobody but the function decides.
"""
from typing import Iterable, Iterator

from actors.scout.assign import _is_marketplace
from actors.scout.markets_state import ScoutMarketsState
from actors.scout.probe_state import ScoutProbeState
from actors.scout.shares import Seat, balanced_shares
from models.systems.waypoint import Waypoint
from runtime.state import BaseState


def scouting_probes(actors: Iterable[BaseState], system: str) -> list[ScoutProbeState]:
    """The live probes scouting markets of `system` (discovery jobs, with no markets, are not), also those another
    actor runs as its sub-actor (an exploration leg's)."""
    return [a for a in all_scouting_probes(actors) if a.system == system]


def all_scouting_probes(actors: Iterable[BaseState]) -> list[ScoutProbeState]:
    """`scouting_probes` of every system."""
    return [a for a in _with_subs(actors) if isinstance(a, ScoutProbeState) and not a.finished and a.markets]


def _with_subs(actors: Iterable[BaseState]) -> Iterator[BaseState]:
    """Each actor and the chain of sub-actors it is running, outermost first."""
    for actor in actors:
        while actor is not None:
            yield actor
            actor = actor.sub


def covered_markets(actors: list[BaseState], system: str, balanced: bool | None = None) -> tuple[set[str], bool]:
    """
    Markets of `system` that running actors already scout: the rotations of running ScoutProbes (only the balanced
    ones, or only the others, if `balanced` is given), and of the probes a ScoutMarkets is about to restart. Also
    whether a probe is discovering the system's markets.
    """
    live = [actor for actor in actors if not actor.finished and getattr(actor, "system", None) == system]
    probes = [p for p in scouting_probes(live, system) if balanced is None or p.balanced is balanced]
    covered = {market for probe in probes for market in probe.markets}
    if balanced is not True:
        covered |= {market for actor in live if isinstance(actor, ScoutMarketsState)
                    for ship in actor.restart_at for market in actor.assignment.get(ship, [])}
    discovering = any(isinstance(a, ScoutProbeState) and not a.markets for a in live)
    return covered, discovering


def system_shares(system: str, waypoints: list[Waypoint], actors: list[BaseState],
                  newcomers: dict[str, str] | None = None, skip: set[str] = frozenset()) -> dict[str, list[str]]:
    """
    Every balanced probe's share of `system`, and each newcomer's (ship -> where it is): the marketplaces that no
    other scouting covers (less `skip`, those not worth reading again: `worth.idle_markets`), cut by
    `balanced_shares` between the running balanced probes (kept on what they scout) and the newcomers. Deterministic,
    so every probe that computes it gets the same answer.
    """
    coords = {w.symbol: (w.x, w.y) for w in waypoints}
    fixed, _ = covered_markets(actors, system, balanced=False)
    markets = [w.symbol for w in waypoints if _is_marketplace(w) and w.symbol not in fixed | set(skip)]
    seats = {p.ship: Seat(p.current or p.markets[0], p.markets)
             for p in scouting_probes(actors, system) if p.balanced}
    seats.update({ship: Seat(where) for ship, where in (newcomers or {}).items() if ship not in seats})
    return balanced_shares(markets, coords, seats)
