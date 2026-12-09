"""Which probe scouts which piece of the split: a pure, deterministic matching that keeps running probes on what they
already scout, so that probes computing it at different times agree."""
import math
from dataclasses import dataclass, field
from fractions import Fraction

from actors.scout.split import Coords, distance, split_tour


@dataclass(frozen=True)
class Seat:
    """A probe taking part in a split: where it is (or is going), and the rotation it scouts now ([] if none)."""
    position: str | None
    rotation: list[str] = field(default_factory=list)


def balanced_shares(markets: list[str], coords: Coords, probes: dict[str, Seat]) -> dict[str, list[str]]:
    """
    Cut `markets` into one piece per probe (`split_tour`; fewer if there are fewer markets) and give each piece to a
    probe: the pairs whose rotation and piece overlap most (Jaccard: shared / either) first, then the nearest (the
    probe's position to the piece's nearest market), then by symbol. Each share is the piece in tour order, from the
    end nearer the probe. Probes left without a piece are not in the result. Deterministic.
    """
    markets = sorted({m for m in markets if m in coords})
    pieces = split_tour(markets, coords, len(probes))
    pairs = sorted((_score(seat, piece, coords), ship, index) for ship, seat in probes.items()
                   for index, piece in enumerate(pieces))
    shares: dict[str, list[str]] = {}
    taken: set[int] = set()
    for _, ship, index in pairs:
        if ship not in shares and index not in taken:
            shares[ship] = _oriented(pieces[index], probes[ship].position, coords)
            taken.add(index)
    return dict(sorted(shares.items()))


def _score(seat: Seat, piece: list[str], coords: Coords) -> tuple[Fraction, float]:
    """Smaller is a better match: (- overlap, distance)."""
    shared, either = set(seat.rotation) & set(piece), set(seat.rotation) | set(piece)
    return -Fraction(len(shared), len(either)), _distance_to(seat.position, piece, coords)


def _distance_to(position: str | None, piece: list[str], coords: Coords) -> float:
    if position not in coords:
        return math.inf
    return min(distance(coords, position, market) for market in piece)


def _oriented(piece: list[str], position: str | None, coords: Coords) -> list[str]:
    """The piece as a rotation from its market nearest `position`, in the direction with the shorter way round
    (forward on ties; unchanged for an unknown position)."""
    if position not in coords or len(piece) < 2:
        return list(piece)
    start = min(range(len(piece)), key=lambda i: (distance(coords, position, piece[i]), i))
    forward = piece[start:] + piece[:start]
    backward = [forward[0]] + forward[:0:-1]
    return min([forward, backward], key=lambda order: _path_length(order, coords))


def _path_length(order: list[str], coords: Coords) -> float:
    return sum(distance(coords, a, b) for a, b in zip(order, order[1:]))
