"""ScoutLeg's phases and state."""
from datetime import timedelta
from enum import StrEnum
from typing import Literal

from actors.explore.state import POLL_LEG
from actors.scout import DEFAULT_REFRESH
from runtime.leases import ship_lease
from runtime.state import BaseState


class LegPhase(StrEnum):
    SHIP = "SHIP"  # read the ship (where is it?)
    SAW_SHIP = "SAW_SHIP"
    SAW_WAYPOINTS = "SAW_WAYPOINTS"
    PLAN = "PLAN"  # the probe's share of the system's markets, or done
    SCOUTED = "SCOUTED"  # a round (or, for `forever`, the probe's run) ended
    AT_YARD = "AT_YARD"  # `yards`: there; read its ship prices
    READ_YARD = "READ_YARD"


class ScoutLegState(BaseState):
    kind: Literal["explore_leg"] = "explore_leg"
    phase: LegPhase = LegPhase.SHIP

    ship: str
    system: str
    forever: bool = False  # keep scouting until cancelled; else DONE once the system's first read is complete
    poll: timedelta = POLL_LEG
    refresh: timedelta = DEFAULT_REFRESH
    reread: timedelta | None = None  # the probe's (`ScoutProbeState.reread`), for `forever` legs
    yards: list[str] | None = None  # not None: only read the ship prices of these shipyards, in turn, then end

    at: str | None = None  # the waypoint the probe is at
    rounds: int = 0
    failures: int = 0
    unread: int | None = None  # markets and shipyards unread after the last round
    stalls: int = 0  # rounds in a row that left `unread` as it was
    complete: bool = False  # the first read was complete (or stopped being waitable) when the leg ended

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}

    def parked(self) -> str | None:
        """A `forever` leg between rounds: the probe stays and re-scouts (a claim waiting on the other probes)."""
        waiting = self.forever and self.phase is LegPhase.PLAN and self.busy_until is not None
        return f"{self.ship} scouting {self.system} until cancelled" if waiting else None
