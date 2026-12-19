"""ScoutMarkets' state, and the backoff before a failed probe restarts."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import ClassVar, Literal

from actors.scout.assign import DEFAULT_REFRESH, MAX_RESTART_BACKOFF, RESTART_BACKOFF
from runtime.leases import ship_lease
from runtime.state import BaseState


def restart_backoff(restarts: int) -> timedelta:
    """How long ScoutMarkets waits before restarting a probe that has been restarted `restarts` times in a row."""
    return min(MAX_RESTART_BACKOFF, RESTART_BACKOFF * 2 ** restarts)


class ScoutPhase(StrEnum):
    SHIPS = "SHIPS"  # fetch our ships
    WAYPOINTS = "WAYPOINTS"  # read their positions, fetch the waypoints
    ASSIGN = "ASSIGN"  # read them, assign markets, spawn the probes
    COLLECT = "COLLECT"  # a probe finished, or a restart is due: restart failed probes; done when none is left


class ScoutMarketsState(BaseState):
    member_role: ClassVar[str] = "probe"  # what its ship is in an operation (the members protocol)
    kind: Literal["scout_markets"] = "scout_markets"
    phase: ScoutPhase = ScoutPhase.SHIPS

    system: str
    ships: list[str]  # the probes (any ship works; probes need no fuel)
    markets: list[str] | None = None  # markets to watch; None: every marketplace of the system
    refresh: timedelta = DEFAULT_REFRESH
    max_rounds: int | None = None  # passed to every probe; None: run until cancelled
    max_restarts: int = 3  # restarts of one probe in a row (without a successful read in between) before giving up

    positions: dict[str, str] = {}  # ship -> waypoint it is at (or flying to)
    assignment: dict[str, list[str]] = {}  # ship -> its rotation
    idle: list[str] = []  # probes left without a market
    shipyards: list[str] = []  # the markets that are also shipyards (their probes read those too)
    restarts: dict[str, int] = {}  # ship -> restarts of its probe in a row
    restart_at: dict[str, datetime] = {}  # ship -> when its failed probe is restarted (the parent holds the ship)
    failed: list[str] = []  # ships given up: their probe failed after max_restarts, or the ship was taken meanwhile
    cancelled: list[str] = []  # ships whose probe was cancelled on its own (not restarted)
    problems: dict[str, str] = {}  # ship -> why its probe last failed

    def claims(self) -> set[str]:
        # Until the probes are spawned: every ship. Then the probes hold their own ships; the parent holds only the
        # ships of failed probes waiting for their restart, so nothing else takes them meanwhile.
        if self.phase is ScoutPhase.COLLECT:
            return {ship_lease(ship) for ship in self.restart_at}
        return {ship_lease(ship) for ship in self.ships}
