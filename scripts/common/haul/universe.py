"""The known markets, waypoints and jump gates, and the time a ship needs between two waypoints."""
import math

from scripts.common.haul.config import HaulConfig
from scripts.common.haul.model import Quote, system_of

BURN_FACTOR, JUMP_OVERHEAD = 12.5, 20


class Universe:
    def __init__(self) -> None:
        self.quotes: dict[str, dict[str, Quote]] = {}  # market -> good -> price
        self.coords: dict[str, tuple[int, int]] = {}
        self.gates: dict[str, str] = {}  # system -> its built gate
        self.links: dict[str, dict[str, int]] = {}  # system -> {system one jump away: cooldown}
        self.jump_price: dict[str, int] = {}  # system -> ANTIMATTER there
        self._paths: dict[tuple[str, int], dict[str, list[str]]] = {}

    def set_market(self, market: str, quotes: list[Quote]) -> None:
        self.quotes[market] = {q.good: q for q in quotes}

    def set_gate(self, system: str, gate: str, links: dict[str, tuple[str, int]]) -> None:
        """`links`: system -> (its gate, the cooldown of a jump there)."""
        self.gates[system] = gate
        self.links[system] = {s: cooldown for s, (_, cooldown) in links.items()}
        for other, (waypoint, _) in links.items():
            self.gates.setdefault(other, waypoint)
        self._paths.clear()

    def path(self, start: str, dest: str, max_jumps: int) -> list[str] | None:
        """The systems to jump to in turn, fewest jumps (then least cooldown); None: not within `max_jumps`."""
        if (start, max_jumps) not in self._paths:
            found, frontier = {start: []}, [start]
            for _ in range(max_jumps):
                nxt: dict[str, list[str]] = {}
                for here in sorted(frontier, key=lambda s: self._cooldown(s, found)):
                    for there in self.links.get(here, {}):
                        if there not in found and there not in nxt:
                            nxt[there] = [*found[here], there]
                found.update(nxt)
                frontier = list(nxt)
            self._paths[start, max_jumps] = found
        return self._paths[start, max_jumps].get(dest)

    def _cooldown(self, system: str, paths: dict[str, list[str]]) -> int:
        hops = paths[system]
        return sum(self.links[a][b] for a, b in zip([system, *hops], hops) if b in self.links.get(a, {}))

    def flight(self, a: str, b: str, speed: int) -> float:
        if a == b:
            return 0.0
        (x1, y1), (x2, y2) = self.coords[a], self.coords[b]
        return round(max(1, round(math.hypot(x2 - x1, y2 - y1))) * BURN_FACTOR / speed + 15)

    def travel(self, a: str, b: str, speed: int, cfg: HaulConfig) -> tuple[float, tuple[str, ...]] | None:
        """(seconds, gates to jump to in turn) from waypoint `a` to `b`; None: no known way."""
        here, there = system_of(a), system_of(b)
        if a not in self.coords or b not in self.coords:
            return None
        if here == there:
            return self.flight(a, b, speed), ()
        systems = self.path(here, there, cfg.max_jumps)
        if systems is None or self.gates.get(here) not in self.coords or self.gates.get(there) not in self.coords:
            return None
        hops = [here, *systems]
        waits = sum(self.links[x][y] for x, y in zip(hops[:-2], hops[1:-1]))  # the last cooldown runs while flying on
        seconds = (self.flight(a, self.gates[here], speed) + waits + JUMP_OVERHEAD * len(systems)
                   + self.flight(self.gates[there], b, speed))
        return seconds, tuple(self.gates[s] for s in systems)

    def reaches(self, a: str, b: str, cfg: HaulConfig) -> bool:
        """Whether `travel` knows a way from waypoint `a` to `b` (checked before any list of markets is cut)."""
        return self.travel(a, b, 1, cfg) is not None

    def fare(self, start: str, via: tuple[str, ...], cfg: HaulConfig) -> int:
        """What the jumps from waypoint `start` through `via` cost: ANTIMATTER bought at each gate left."""
        left = [system_of(start), *(system_of(g) for g in via)][:-1]
        return sum(self.jump_price.get(s, cfg.jump_price) for s in left)
