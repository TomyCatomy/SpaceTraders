"""Scouting constants, and which probe reads which markets."""
import math
from datetime import timedelta

from models.systems.waypoint import Waypoint

DEFAULT_REFRESH = timedelta(minutes=15)


MAX_FAILURES_IN_ROW = 5  # failed trips or reads without a successful read in between before a probe gives up


RESTART_BACKOFF = timedelta(minutes=1)  # ScoutMarkets restarts a failed probe after 1 min, then 2, 4, ...


MAX_RESTART_BACKOFF = timedelta(hours=1)


class ScoutError(Exception):
    """A scouting order that cannot work (unknown ship or market, a probe that keeps failing). Permanent."""


def _is_marketplace(waypoint: Waypoint) -> bool:
    return any(t.symbol == "MARKETPLACE" for t in waypoint.traits or [])


def _is_shipyard(waypoint: Waypoint) -> bool:
    return any(t.symbol == "SHIPYARD" for t in waypoint.traits or [])


def _distance(coords: dict[str, tuple[int, int]], a: str, b: str) -> float:
    (ax, ay), (bx, by) = coords[a], coords[b]
    return math.hypot(ax - bx, ay - by)


def _tour(start: str, others: list[str], coords: dict[str, tuple[int, int]]) -> list[str]:
    """Nearest-neighbour order from `start` through `others` (ties by symbol)."""
    tour, left = [start], set(others)
    while left:
        nearest = min(left, key=lambda m: (_distance(coords, tour[-1], m), m))
        tour.append(nearest)
        left.remove(nearest)
    return tour


def assign_markets(positions: dict[str, str], markets: list[str],
                   coords: dict[str, tuple[int, int]]) -> dict[str, list[str]]:
    """
    Give each probe (ship -> the waypoint it is at or flying to) an ordered rotation of markets; every market goes to
    exactly one probe. Probes left without a market are not in the result. Deterministic.
    """
    markets = sorted(set(markets))
    seeds = _seeds(positions, markets, coords)
    clusters: dict[str, list[str]] = {ship: [] for ship in seeds}
    for market in (m for m in markets if m not in seeds.values()):
        clusters[min(seeds, key=lambda s: (_distance(coords, seeds[s], market), seeds[s]))].append(market)
    return {ship: _tour(seeds[ship], clusters[ship], coords) for ship in sorted(seeds)}


def _seeds(positions: dict[str, str], markets: list[str], coords: dict[str, tuple[int, int]]) -> dict[str, str]:
    """Each probe's first market: the closest probe/market pairs first, one market per probe."""
    pairs = sorted((_distance(coords, where, m), ship, m) for ship, where in positions.items() for m in markets)
    seeds: dict[str, str] = {}
    for _, ship, market in pairs:
        if ship not in seeds and market not in seeds.values():
            seeds[ship] = market
    return seeds
