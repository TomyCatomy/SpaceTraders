"""How many probes scout a system: the fewest whose balanced shares keep every market re-read in time."""
from actors.scout.split import rotation_cost, split_tour


def probes_for(coords: dict[str, tuple[int, int]], refresh: float, floor: int, ceiling: int) -> tuple[int, float]:
    """(probes, the longest rotation in seconds with that many): the smallest k in [floor, ceiling] whose tour cut
    into k arcs has no rotation longer than `refresh`, else `ceiling`; never more than there are markets."""
    if not coords:
        return 0, 0.0
    top = max(1, min(ceiling, len(coords)))
    for k in range(max(1, min(floor, top)), top + 1):
        longest = max(rotation_cost(piece, coords) for piece in split_tour(list(coords), coords, k))
        if longest <= refresh:
            return k, longest
    return top, longest
