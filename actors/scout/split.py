"""A system's markets cut into k compact pieces of about equal travel work (pure, deterministic)."""
import functools
import math

Coords = dict[str, tuple[int, int]]

HOP_SECONDS = 15  # the fixed part of a CRUISE flight
SECONDS_PER_UNIT = 25 / 9  # CRUISE time per distance unit at a probe's speed (9)
READ_SECONDS = 2  # a market read (one request, more under load)


def distance(coords: Coords, a: str, b: str) -> float:
    (ax, ay), (bx, by) = coords[a], coords[b]
    return math.hypot(ax - bx, ay - by)


def tour(markets: list[str], coords: Coords) -> list[str]:
    """A closed tour through every market (back to the first at the end): nearest neighbour from the market farthest
    from the centre (ties by symbol), then improved with 2-opt."""
    markets = sorted(set(markets))
    if len(markets) < 4:
        return markets
    cx = sum(coords[m][0] for m in markets) / len(markets)
    cy = sum(coords[m][1] for m in markets) / len(markets)
    start = min(markets, key=lambda m: (-math.hypot(coords[m][0] - cx, coords[m][1] - cy), m))
    path, left = [start], set(markets) - {start}
    while left:
        path.append(min(left, key=lambda m: (distance(coords, path[-1], m), m)))
        left.remove(path[-1])
    return _two_opt(path, coords)


def _two_opt(path: list[str], coords: Coords) -> list[str]:
    """Reverse segments while that shortens the closed tour."""
    def d(i: int, j: int) -> float:
        return distance(coords, path[i % len(path)], path[j % len(path)])
    improved = True
    while improved:
        improved = False
        for i in range(1, len(path) - 1):
            for j in range(i + 1, len(path)):
                if d(i - 1, j) + d(i, j + 1) < d(i - 1, i) + d(j, j + 1) - 1e-9:
                    path[i:j + 1] = reversed(path[i:j + 1])
                    improved = True
    return path


def rotation_cost(piece: list[str], coords: Coords) -> float:
    """Seconds one round of `piece` takes a probe: a read and a flight per market, back to the start (a parked probe
    flies no more, but counting its arrival keeps pieces of one from looking free)."""
    hops = [distance(coords, a, b) for a, b in zip(piece, piece[1:] + piece[:1])]
    return len(piece) * (READ_SECONDS + HOP_SECONDS) + sum(hops) * SECONDS_PER_UNIT


def split_tour(markets: list[str], coords: Coords, k: int) -> list[list[str]]:
    """`markets` as min(k, n) non-empty arcs of the closed tour, from the offset and cuts whose costliest rotation
    costs least (then the least sum of squared costs), so the pieces are about equally much work. Deterministic;
    memoized (probes ask again at every market, with the same markets)."""
    places = tuple(sorted((m, *coords[m]) for m in set(markets)))
    return [list(piece) for piece in _split(places, k)]


@functools.lru_cache(maxsize=256)
def _split(places: tuple[tuple[str, int, int], ...], k: int) -> tuple[tuple[str, ...], ...]:
    coords = {m: (x, y) for m, x, y in places}
    path = tour(list(coords), coords)
    k = min(k, len(path))
    if k <= 0:
        return ()
    arcs = _ArcCosts(path, coords)
    _, offset, cuts = min(_cuts(arcs, offset, k) for offset in range(len(path) if k > 1 else 1))
    bounds = list(zip(cuts, cuts[1:] + [len(path)]))
    return tuple(tuple(path[(offset + i) % len(path)] for i in range(a, b)) for a, b in bounds)


class _ArcCosts:
    """rotation_cost of every arc of the closed tour in O(1), from prefix sums of the hop lengths."""
    def __init__(self, path: list[str], coords: Coords):
        self.path, self.coords, self.n = path, coords, len(path)
        hops = [distance(coords, path[i % self.n], path[(i + 1) % self.n]) for i in range(2 * self.n)]
        self.prefix = [0.0]
        for hop in hops:
            self.prefix.append(self.prefix[-1] + hop)

    def cost(self, start: int, length: int) -> float:
        inner = self.prefix[start + length - 1] - self.prefix[start]
        closing = distance(self.coords, self.path[start % self.n], self.path[(start + length - 1) % self.n])
        return length * (READ_SECONDS + HOP_SECONDS) + (inner + closing) * SECONDS_PER_UNIT


def _cuts(arcs: _ArcCosts, offset: int, k: int) -> tuple[tuple[float, float], int, list[int]]:
    """((largest cost, sum of squared costs), offset, where each piece starts counted from offset), least first: DP
    over (pieces, markets covered)."""
    n = arcs.n
    best = {(0, 0): ((0.0, 0.0), 0)}  # (pieces, markets covered) -> (score, start of the last piece)
    for p in range(1, k + 1):
        for j in range(p, n - (k - p) + 1):
            best[p, j] = min((_add(best[p - 1, i][0], arcs.cost(offset + i, j - i)), i)
                             for i in range(p - 1, j) if (p - 1, i) in best)
    starts, j = [], n
    for p in range(k, 0, -1):
        starts.append(best[p, j][1])
        j = starts[-1]
    return best[k, n][0], offset, starts[::-1]


def _add(score: tuple[float, float], cost: float) -> tuple[float, float]:
    return max(score[0], round(cost, 6)), score[1] + cost * cost
