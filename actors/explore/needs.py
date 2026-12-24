"""How many probes each claimed system needs, which it has beyond that, and which it lacks (pure)."""
from typing import Any

from actors.explore.state import ExploreState, ProbeRec, Step
from actors.scout import probe_need, scouting_probes
from runtime.actor import StepContext

ONWARD_STEPS = (Step.ARRIVED, Step.SCOUTING, Step.READY)
_READING = (Step.ARRIVED, Step.SCOUTING)


def available(s: ExploreState) -> int:
    """Probes that will be free to claim a system: bought here and not sent yet, and probes still to be bought."""
    onward = sum(1 for p in s.fleet.values() if p.role == "onward" and p.step in ONWARD_STEPS)
    return onward + sum(max(p.supply, p.ordering) for p in s.fleet.values())


def holders(s: ExploreState, system: str) -> list[ProbeRec]:
    """The probes in `system`, or on their way there."""
    return [p for p in s.fleet.values() if p.step is not Step.LOST
            and (p.target if p.step is Step.TRAVELLING else p.system) == system]


def _outside(s: ExploreState, ctx: StepContext, system: str) -> int:
    """Probes of others that scout `system` (home's scout operation)."""
    running = scouting_probes(ctx.supervisor.running(), system)
    return len({a.ship for a in running if a.balanced} - set(s.fleet))


def needs(s: ExploreState, ctx: StepContext, reader: Any) -> dict[str, int]:
    """Reached system -> the probes of ours it needs; systems whose first read is under way are left out."""
    found: dict[str, int] = {}
    for system, rec in s.systems.items():
        if not s.balance or not rec.reached:
            continue
        read = reader.first_read(system)
        if (read is None or not read.complete) and any(p.step in _READING for p in holders(s, system)):
            continue
        need = probe_need(reader, system, s.probe_refresh.total_seconds())
        if need is not None:
            found[system] = max(0, need - _outside(s, ctx, system))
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
