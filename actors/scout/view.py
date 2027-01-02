"""What the scouting of a system looks like: its probes, their shares, and how far the first full read is."""
from typing import Any

from pydantic import BaseModel

from actors.scout.assign import _is_marketplace
from actors.scout.peers import scouting_probes, system_shares
from actors.scout.worth import idle_markets
from runtime.cache.views import FirstRead
from runtime.state import BaseState


class ProbeView(BaseModel):
    actor_id: str
    ship: str
    balanced: bool  # takes part in re-cuts (the scout job's probes)
    markets: list[str]  # its share now, in rotation order
    target: list[str] | None  # a balanced probe's share in the current split; it takes it after its current market
    current: str | None
    visited: list[str]  # done this round
    rounds: int
    reads: int
    recuts: int


class ScoutingView(BaseModel):
    system: str
    first_read: FirstRead | None  # None: the system's waypoints are not cached yet
    probes: list[ProbeView]
    unscouted: list[str]  # marketplaces in no probe's rotation ([] while the waypoints are not cached)


def scouting_view(system: str, actors: list[BaseState], reader: Any) -> ScoutingView:
    """The running probes of `system` (ScoutProbes, also ScoutMarkets' children) with their shares, the split a
    re-cut would give the balanced ones, and `CacheReader.first_read`."""
    probes = sorted(scouting_probes(actors, system), key=lambda p: p.ship)
    known = reader.waypoints(system) if reader is not None else None
    waypoints = known.value if known is not None else []
    idle = idle_markets(reader, waypoints) if waypoints else set()
    targets = system_shares(system, waypoints, actors, skip=idle) if waypoints else {}
    scouted = {market for probe in probes for market in probe.markets}
    return ScoutingView(
        system=system, first_read=reader.first_read(system) if reader is not None else None,
        probes=[_probe_view(p, targets.get(p.ship, []) if p.balanced and waypoints else None) for p in probes],
        unscouted=[w.symbol for w in waypoints if _is_marketplace(w) and w.symbol not in scouted | idle])


def _probe_view(probe: Any, target: list[str] | None) -> ProbeView:
    return ProbeView(actor_id=probe.actor_id, ship=probe.ship, balanced=probe.balanced, markets=probe.markets,
                     target=target, current=probe.current, visited=probe.visited, rounds=probe.rounds,
                     reads=probe.reads, recuts=probe.recuts)
