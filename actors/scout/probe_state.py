"""ScoutProbe's state."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

from actors.scout.assign import DEFAULT_REFRESH
from runtime.leases import ship_lease
from runtime.state import BaseState


class ProbePhase(StrEnum):
    TRAVEL = "TRAVEL"  # fly to the current market (with no markets: fetch the system's waypoints instead)
    DISCOVERED = "DISCOVERED"  # the waypoints are in the cache: done
    ARRIVED = "ARRIVED"  # read the trip's outcome
    READ = "READ"  # read the market
    READ_DONE = "READ_DONE"  # take the read; then the shipyard, if there is one, else move on
    SHIPYARD = "SHIPYARD"  # read the shipyard at the current market
    SHIPYARD_DONE = "SHIPYARD_DONE"  # take the read, move on, wait for the next round


class ScoutProbeState(BaseState):
    kind: Literal["scout_probe"] = "scout_probe"
    phase: ProbePhase = ProbePhase.TRAVEL

    ship: str
    system: str
    markets: list[str]  # the rotation, visited in this order; empty: discover the system's markets (scout job)
    refresh: timedelta = DEFAULT_REFRESH  # a round starts at most this often
    max_rounds: int | None = None  # stop after this many rounds; None: run until cancelled
    shipyards: list[str] = []  # markets of the rotation that are also shipyards: read those too (ship prices)

    cursor: int = 0  # index of the current market
    round_started: datetime | None = None  # when the current round began
    rounds: int = 0  # rounds completed
    reads: int = 0  # successful market reads
    arrived: bool = False  # at the market (single-market probes skip the trip after that)
    failures_in_row: int = 0  # failed trips or reads since the last successful read
    # The latest outcome, overwritten each time (no history on the state; prices go to the cache).
    last_market: str | None = None
    last_read_at: datetime | None = None
    last_goods_priced: int | None = None  # trade goods in the last read (0: no prices seen, e.g. not there yet)
    shipyard_reads: int = 0  # successful shipyard reads
    last_ships_priced: int | None = None  # ship types with prices in the last shipyard read
    last_problem: str | None = None

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}
