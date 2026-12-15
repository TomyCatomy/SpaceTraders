"""Scouting constants, and which probe reads which markets."""
from datetime import timedelta

from actors.scout.shares import Seat, balanced_shares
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


def assign_markets(positions: dict[str, str], markets: list[str],
                   coords: dict[str, tuple[int, int]]) -> dict[str, list[str]]:
    """
    Give each probe (ship -> the waypoint it is at or flying to) an ordered rotation of markets: `balanced_shares`
    with no rotations yet, so the system's tour cut into pieces of about equal work, each to the nearest probe.
    Every market goes to exactly one probe; probes left without a market are not in the result. Deterministic.
    """
    return balanced_shares(markets, coords, {ship: Seat(where) for ship, where in positions.items()})
