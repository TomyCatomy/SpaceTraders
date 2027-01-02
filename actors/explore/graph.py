"""The map Explore knows (pure): which systems a probe can still claim, and the gates to jump through to get there."""
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from actors.explore.state import ExploreState

_MEMO: ContextVar[dict[tuple[str, str], Any] | None] = ContextVar("explore_map", default=None)


@contextmanager
def one_map() -> Iterator[None]:
    """For one decision: each system's links and each search are worked out once. Safe because a decision maps
    nothing and builds no gate; a system it claims is not mapped, so it leads nowhere before and after."""
    token = _MEMO.set({})
    try:
        yield
    finally:
        _MEMO.reset(token)


def _once(key: tuple[str, str], make: Callable[[], Any]) -> Any:
    memo = _MEMO.get()
    if memo is None:
        return make()
    if key not in memo:
        memo[key] = make()
    return memo[key]


def _open(s: ExploreState, system: str) -> bool:
    """Whether a system can be claimed: gate known built, within the limits, not given up on."""
    gate = s.gates.get(system)
    return system not in s.systems and gate is not None and gate.built is True


def _links(s: ExploreState, system: str) -> list[str]:
    """The built systems the gate of `system` leads to (nothing from a system that is not mapped or not built)."""
    def make() -> list[str]:
        rec, gate = s.systems.get(system), s.gates.get(system)
        if rec is None or not rec.mapped or gate is None or gate.built is not True:
            return []
        return sorted(o for o in gate.links if (far := s.gates.get(o)) is not None and far.built is True)
    return _once(("links", system), make)


def reachable(s: ExploreState, origin: str) -> dict[str, list[str]]:
    """Every system a probe at `origin` can get to through built gates, expanding only claimed systems (whose
    connections are known): system -> the systems jumped to, in order; fewest jumps first. Do not change it."""
    return _once(("paths", origin), lambda: _search(s, origin))


def _search(s: ExploreState, origin: str) -> dict[str, list[str]]:
    paths: dict[str, list[str]] = {origin: []}
    queue = deque([origin])
    while queue:
        here = queue.popleft()
        for other in _links(s, here):
            if other not in paths:
                paths[other] = [*paths[here], other]
                if other in s.systems:
                    queue.append(other)
    return paths


def hops(s: ExploreState, origins: Iterable[str], target: str) -> int | None:
    """The fewest jumps from any of `origins` to `target`: one search from all of them; None if none gets there."""
    level = set(origins)
    seen, jumps = set(level), 0
    while level:
        if target in level:
            return jumps
        level = {other for here in level for other in _links(s, here)} - seen
        seen |= level
        jumps += 1
    return None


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


def _next_to(s: ExploreState, system: str) -> set[str]:
    """The `candidates` of `system` one jump from it, without searching the map."""
    if len(s.systems) >= s.max_systems or depth_of(s, system) + 1 > s.max_depth:
        return set()
    return {other for other in _links(s, system) if _open(s, other)}


def frontier(s: ExploreState) -> list[str]:
    """The unclaimed systems the claimed ones lead to (within the limits), worth most first (`_worth`); no more than
    `max_systems` leaves room for."""
    found: set[str] = set()
    for system, rec in s.systems.items():
        if rec.reached:
            found |= _next_to(s, system)
    return sorted(found, key=lambda system: (-_worth(s, system), system))[:slots(s)]


def open_systems(s: ExploreState) -> set[str]:
    """Every unclaimed system next to a reached one, within `max_depth`, whatever `max_systems` says."""
    return {other for system, rec in s.systems.items() if rec.reached and rec.depth + 1 <= s.max_depth
            for other in _links(s, system) if _open(s, other)}


def open_neighbours(s: ExploreState, system: str) -> int:
    """How many unclaimed systems `system`'s gate leads to directly."""
    return len(_next_to(s, system))


def _worth(s: ExploreState, system: str) -> float:
    """The goods within reach of `system` (`goods.py`), or its markets (`claim_order`)."""
    gate = s.gates.get(system)
    return s.worth(system, 0 if gate is None or gate.markets is None else gate.markets)


def best(s: ExploreState, paths: dict[str, list[str]]) -> str | None:
    """The system worth most per jump to it (`_worth`; then the fewest jumps, then the first by name)."""
    def rank(system: str) -> tuple[float, int, str]:
        jumps = len(paths[system])
        return -_worth(s, system) / max(1, jumps), jumps, system
    return min(paths, key=rank) if paths else None


def gates_of(s: ExploreState, path: list[str]) -> list[str]:
    """The gates to jump to in turn along `path` (TravelTo `via`): each system's gate."""
    return [s.gates[system].gate for system in path]
