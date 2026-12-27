"""Which markets get a probe of their own, which of those are wanted now, and the probes each system needs (pure)."""
from collections import Counter

from actors.market_rank.weights import RankWeights


def select(base: dict[str, float], current: set[str], w: RankWeights) -> list[str]:
    """The `station_fraction` of markets with the highest base score, best first; one already stationed counts
    `station_bonus` as much, so a newcomer must beat it by that."""
    count = round(w.station_fraction * len(base))
    keyed = sorted((m for m in base if base[m] > 0),
                   key=lambda m: (-base[m] * (w.station_bonus if m in current else 1), m))
    return keyed[:count]


def released(stations: list[str], filled: set[str], w: RankWeights) -> list[str]:
    """The stations wanted now: the filled ones, and the best `stations_pending` of the others."""
    waiting = [m for m in stations if m not in filled][:w.stations_pending]
    return [m for m in stations if m in filled or m in set(waiting)]


def floors(wanted: list[str], systems: dict[str, str], readable: set[str]) -> dict[str, int]:
    """System with a wanted station -> the probes it needs at least: one a station, and one more to read the rest
    (`readable`: the markets worth reading at all)."""
    found = Counter(systems[m] for m in wanted)
    rest = {systems[m] for m in readable - set(wanted)}
    return {system: count + (system in rest) for system, count in found.items()}
