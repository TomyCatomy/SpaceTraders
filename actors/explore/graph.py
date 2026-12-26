"""The map Explore knows (pure): which systems a probe can still claim, and the gates to jump through to get there."""
from actors.explore.state import ExploreState


def _open(s: ExploreState, system: str) -> bool:
    """Whether a system can be claimed: gate known built, within the limits, not given up on."""
    gate = s.gates.get(system)
    return system not in s.systems and gate is not None and gate.built is True


def _links(s: ExploreState, system: str) -> list[str]:
    """The built systems the gate of `system` leads to (nothing from a system that is not mapped or not built)."""
    rec, gate = s.systems.get(system), s.gates.get(system)
    if rec is None or not rec.mapped or gate is None or gate.built is not True:
        return []
    return sorted(other for other in gate.links if s.gates.get(other) is not None and s.gates[other].built is True)


def reachable(s: ExploreState, origin: str) -> dict[str, list[str]]:
    """Every system a probe at `origin` can get to through built gates, expanding only claimed systems (whose
    connections are known): system -> the systems jumped to, in order; fewest jumps first."""
    paths: dict[str, list[str]] = {origin: []}
    queue = [origin]
    while queue:
        here = queue.pop(0)
        for other in _links(s, here):
            if other not in paths:
                paths[other] = [*paths[here], other]
                if other in s.systems:
                    queue.append(other)
    return paths


def slots(s: ExploreState) -> int:
    """How many more systems may be claimed."""
    return max(0, s.max_systems - len(s.systems))


def depth_of(s: ExploreState, origin: str) -> int:
    rec = s.systems.get(origin)
    return 0 if rec is None else rec.depth


def candidates(s: ExploreState, origin: str) -> dict[str, list[str]]:
    """The unclaimed systems a probe at `origin` can claim now: system -> its jumps. Within `max_depth` of the
    claimed system the path leaves from, and while fewer than `max_systems` are claimed."""
    if len(s.systems) >= s.max_systems:
        return {}
    return {system: path for system, path in reachable(s, origin).items()
            if _open(s, system) and depth_of(s, path[-2] if len(path) > 1 else origin) + 1 <= s.max_depth}


def frontier(s: ExploreState) -> list[str]:
    """The unclaimed systems the claimed ones lead to (within the limits), most markets first; no more than
    `max_systems` leaves room for."""
    found: set[str] = set()
    for system, rec in s.systems.items():
        if rec.reached:
            found |= {other for other in candidates(s, system) if other in _links(s, system)}
    return sorted(found, key=lambda system: (-_markets(s, system), system))[:slots(s)]


def open_neighbours(s: ExploreState, system: str) -> int:
    """How many unclaimed systems `system`'s gate leads to directly."""
    return len(set(candidates(s, system)) & set(_links(s, system)))


def _markets(s: ExploreState, system: str) -> int:
    gate = s.gates.get(system)
    return 0 if gate is None or gate.markets is None else gate.markets


def best(s: ExploreState, paths: dict[str, list[str]]) -> str | None:
    """The system with the most markets per jump to it (then the fewest jumps, then the first by name)."""
    def rank(system: str) -> tuple[float, int, str]:
        jumps = len(paths[system])
        return -_markets(s, system) / max(1, jumps), jumps, system
    return min(paths, key=rank) if paths else None


def gates_of(s: ExploreState, path: list[str]) -> list[str]:
    """The gates to jump to in turn along `path` (TravelTo `via`): each system's gate."""
    return [s.gates[system].gate for system in path]
