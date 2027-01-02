"""ScoutProbe's state."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, model_validator

from actors.scout.assign import DEFAULT_REFRESH
from runtime.leases import ship_lease
from runtime.state import BaseState


class ProbePhase(StrEnum):
    TRAVEL = "TRAVEL"  # fly to the current market (with no markets: fetch the system's waypoints instead)
    LOCATED = "LOCATED"  # where the ship is (or is going), read when not known
    HERE = "HERE"  # before leaving: read the market where the probe is (not read in the last minute)
    HERE_DONE = "HERE_DONE"  # take that read; then that waypoint's shipyard, if it is one not read in the last minute
    HERE_SHIPYARD = "HERE_SHIPYARD"  # before leaving: read the shipyard where the probe is
    HERE_SHIPYARD_DONE = "HERE_SHIPYARD_DONE"  # take that read, then travel
    DISCOVERED = "DISCOVERED"  # the waypoints are in the cache: done
    ARRIVED = "ARRIVED"  # read the trip's outcome
    READ = "READ"  # read the market
    READ_DONE = "READ_DONE"  # take the read; then the shipyard, if there is one, else move on
    SHIPYARD = "SHIPYARD"  # read the shipyard at the current market
    SHIPYARD_DONE = "SHIPYARD_DONE"  # take the read, move on, wait for the next round


class QueuedRead(BaseModel):
    """A "get there and read" the ranking put on a probe's queue."""
    model_config = ConfigDict(frozen=True)
    market: str
    since: datetime | None = None  # when it was queued: read since (by anyone), it is dropped


class ScoutProbeState(BaseState):
    member_role: ClassVar[str] = "probe"  # what its ship is in an operation (the members protocol)
    kind: Literal["scout_probe"] = "scout_probe"
    phase: ProbePhase = ProbePhase.TRAVEL

    ship: str
    system: str
    markets: list[str]  # the rotation, visited in this order; empty: discover the system's markets (scout job)
    refresh: timedelta = DEFAULT_REFRESH  # a round starts at most this often
    max_rounds: int | None = None  # stop after this many rounds; None: run until cancelled
    # The age prices may reach: a round that cannot read every market that often leaves the least promising out
    # (actors/scout/lean.py). None: every market every round.
    reread: timedelta | None = None
    shipyards: list[str] = []  # markets of the rotation that are also shipyards: read those too (ship prices)
    # Re-cut the system's markets with the system's other balanced probes after every market (actors/scout/peers.py;
    # the scout job's probes). False: scout `markets` as given (ScoutMarkets' probes, an allow-list).
    balanced: bool = False

    current: str | None = None  # the market being visited (None: not chosen yet)
    visited: list[str] = []  # markets done (read or skipped) this round
    round_started: datetime | None = None  # when the current round began
    skipped: list[str] = []  # markets this round leaves out (`reread`)
    pace: float = 1.0  # how much longer than planned the last round took (`reread`)
    rounds: int = 0  # rounds completed
    reads: int = 0  # successful market reads
    arrived: bool = False  # at `current` (a probe whose next market is where it is skips the trip)
    position: str | None = None  # where the ship is (None: not known, read it before travelling)
    checked: str | None = None  # the position whose reads before leaving are done (rule: actors/scout/here.py)
    failures_in_row: int = 0  # failed trips or reads since the last successful read
    recuts: int = 0  # times a re-cut changed this probe's markets
    # The latest outcome, overwritten each time (no history on the state; prices go to the cache).
    last_market: str | None = None
    last_read_at: datetime | None = None
    last_goods_priced: int | None = None  # trade goods in the last read (0: no prices seen, e.g. not there yet)
    shipyard_reads: int = 0  # successful shipyard reads
    last_ships_priced: int | None = None  # ship types with prices in the last shipyard read
    last_problem: str | None = None
    errand: bool = False  # sent after a wanted market (actors/scout/errand.py): raised priority
    queue: list[QueuedRead] = []  # the reads the ranking gave it, the next first (actors/scout/ranked.py)
    station: str | None = None  # the market it stands at, the only one the ranking gives it
    avoid: str | None = None  # the queued read that just failed: not given again until another succeeded, or
    avoid_until: datetime | None = None  # this time

    @model_validator(mode="before")
    @classmethod
    def _from_single_read(cls, data: Any) -> Any:
        """A state stored with the one read the ranking gave it (`queued`): a queue of that."""
        if not isinstance(data, dict) or "queued" not in data:
            return data
        rest = {key: value for key, value in data.items() if key != "queued"}
        return {**rest, "queue": [{"market": data["queued"]}]} if data["queued"] else rest

    @model_validator(mode="before")
    @classmethod
    def _from_older_store(cls, data: Any) -> Any:
        """A state stored before `current` existed (a `cursor` into `markets`): resume at the same market. A scout
        job's probe stored then (top level) becomes balanced, so it takes part in re-cuts."""
        if not isinstance(data, dict) or "current" in data or "status" not in data or not data.get("markets"):
            return data
        markets = data["markets"]
        cursor = min(int(data.get("cursor", 0)), len(markets) - 1)
        return {**data, "current": markets[cursor], "visited": markets[:cursor],
                "balanced": data.get("parent_id") is None}

    def queued_markets(self) -> list[str]:
        return [read.market for read in self.queue]

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}

    def parked(self) -> str | None:
        """Between rounds: sleeping until the next refresh, at (or heading for) its first market."""
        if self.busy_until is None or self.busy_until != self.round_started:
            return None
        return f"{self.ship} waiting until {self.busy_until.isoformat()} to re-read {self.current or self.system}"
