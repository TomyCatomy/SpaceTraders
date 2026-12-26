"""How many probes each claimed system needs, which it has beyond that, and which it lacks (pure)."""
import asyncio
from typing import Any

from actors.explore.state import ExploreState, ProbeRec, Step
from actors.scout import ScoutProbeState, all_scouting_probes, probe_need
from runtime.actor import StepContext

ONWARD_STEPS = (Step.ARRIVED, Step.SCOUTING, Step.READY)


def available(s: ExploreState, need: dict[str, int] | None = None) -> int:
    """Probes that will be free to claim a system: bought and not needed where they are, and still to be bought."""
    onward = sum(1 for p in s.fleet.values() if free_onward(s, p, need or {}))
    return onward + sum(max(p.supply, p.ordering) for p in s.fleet.values())


def free_onward(s: ExploreState, p: ProbeRec, need: dict[str, int]) -> bool:
    """Bought to go on, not sent yet, and not one its system still needs to be read."""
    return p.role == "onward" and p.step in ONWARD_STEPS and (p.system not in need or extra(s, p, need))


def extra(s: ExploreState, p: ProbeRec, need: dict[str, int]) -> bool:
    """Whether the system of `p` has its probes without it (the claimant counts first)."""
    if p.system not in need:
        return False
    here = sorted(holders(s, p.system), key=lambda q: (q.role != "stay", q.ship))
    return p in here[need[p.system]:]


def holders(s: ExploreState, system: str) -> list[ProbeRec]:
    """The probes in `system`, or on their way there."""
    return [p for p in s.fleet.values() if p.step is not Step.LOST
            and (p.target if p.step is Step.TRAVELLING else p.system) == system]


def _outside(s: ExploreState, probes: list[ScoutProbeState], system: str) -> int:
    """Probes of others that scout `system` (home's scout operation)."""
    return len({a.ship for a in probes if a.system == system and a.balanced} - set(s.fleet))


async def needs(s: ExploreState, ctx: StepContext, reader: Any) -> dict[str, int]:
    """Reached system -> the probes of ours it needs (from its waypoints, so also while its first read runs)."""
    found: dict[str, int] = {}
    running = [] if ctx.supervisor is None else ctx.supervisor.running()
    scouting = all_scouting_probes(running)  # once: there are hundreds of actors
    tiers = s.refresh_tiers()
    for system, rec in s.systems.items():
        if not s.balance or not rec.reached:
            continue
        await asyncio.sleep(0)  # over a hundred systems: let requests go out in between
        need = probe_need(reader, system, s.round_every().total_seconds(), tiers)
        if need is None:
            continue
        found[system] = max(0, need - _outside(s, scouting, system))
    return found


def shortfall(s: ExploreState, need: dict[str, int]) -> dict[str, int]:
    short = {system: count - len(holders(s, system)) for system, count in need.items()}
    return {system: count for system, count in short.items() if count > 0}


def surplus(s: ExploreState, need: dict[str, int]) -> list[ProbeRec]:
    """Settled probes their system does not need, those bought for elsewhere first."""
    found: list[ProbeRec] = []
    for system, count in sorted(need.items()):
        here = holders(s, system)
        free = sorted((p for p in here if p.step is Step.SETTLED and not p.supply),
                      key=lambda p: (p.role == "stay", p.ship))
        found += free[:max(0, len(here) - count)]
    return found
