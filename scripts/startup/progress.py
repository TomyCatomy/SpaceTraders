"""The controller's durable record (`Progress`): the shared record (`scripts/common/progress.py`) plus what the startup
remembers. Everything else it decides from is read from the game (the cache, the actor store), so a lost report only
loses history, never correctness."""
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import field_validator

from scripts.common.progress import Decision, Record, load_record, save_record
from scripts.startup.datarow import DataRow
from scripts.startup.experiment_record import FeedTest
from scripts.startup.plan import GatePlan

__all__ = ["Decision", "Phase", "Progress", "load_progress", "save_progress"]


class Phase(StrEnum):
    """The fixed sequence. A phase is left only forward; `Progress.milestones` records when each was reached."""
    BOOT = "BOOT"  # the home system's waypoints and shipyards in the cache; contracts start
    PROBES = "PROBES"  # a probe parked at each shipyard we buy from, the rest scout
    PLAN = "PLAN"  # the gate's makers and inputs read into a GatePlan (plan_wait at most)
    TRADE = "TRADE"  # cargo ships bought into one trade pool (trade_ships); the command ship picks contracts or trading
    FLEET = "FLEET"  # the extraction fleet bought; the surveyor surveys candidate sites
    EXTRACTION = "EXTRACTION"  # one extraction operation started (mining site + gas giant site, transports)
    GATE = "GATE"  # the gate's buyers bought and BuildGate run until the gate is complete
    DONE = "DONE"  # the home gate is complete

    def at_least(self, other: "Phase") -> bool:
        order = list(Phase)
        return order.index(self) >= order.index(other)


class Progress(Record):
    faction: str | None = None
    phase: Phase = Phase.BOOT
    fleet: dict[str, list[str]] = {}  # ship class -> ships, as last seen
    command_mode: str = "contract"  # what the command ship does: "contract" or "trade" (choice.py)
    command_mode_at: datetime | None = None  # since when
    contract_rate: float | None = None  # net credits/h of the latest measured contracts (kept while trading)
    contract_rate_at: datetime | None = None  # when that was measured
    feeders: list[str] = []  # ships kept for feeding the gate's makers (phases/feed.py)
    borrowed_feeders: list[str] = []  # ... of them, those on loan from the trade pool
    lasting_loans: list[str] = []  # the borrowed ones that are not for a scarce input
    extraction_sites: list[str] = []  # the sites the last extraction start named (a refused start counts against them)
    refused_sites: dict[str, int] = {}  # site -> starts that named it and were refused
    frozen: bool | None = None  # the world's market simulation looks frozen (freeze_note.py); None: not judged yet
    freeze_since: datetime | None = None  # since when it looks frozen
    ship_fund: int = 0  # the ship fund's target (ship_fund.py)
    reset_at: datetime | None = None  # the server's next reset (reset.py)
    pool_size: int | None = None  # the trade pool's measured size (phases/pool_size.py); None: not judged yet
    sized_at: datetime | None = None  # when it last moved or was judged
    pool_target_cut: list[str] = []  # pool ships the script deliberately took out for good: each cuts the pool's target
    plan: GatePlan | None = None  # the gate plan (phases/plan.py); kept across restarts
    checks: dict[str, Any] = {}  # the effect checks' clocks (checks/)
    findings: list[str] = []  # the findings that held at the last tick
    planned_at: datetime | None = None  # the planner's last logged view (shadow.py)
    data: list[DataRow] = []  # the gate data log (datalog.py): the makers' supply and prices over time
    gate_base_prices: dict[str, int] = {}  # gate good -> its first read price (gate_caps.py)
    feed_test: FeedTest | None = None  # the one feeding pause (experiment.py)

    @field_validator("phase", mode="before")
    @classmethod
    def _old_phase(cls, value: Any) -> Any:
        """A report of a run that still earned after the gate: GATE, which finds it complete."""
        return Phase.GATE if value == "EARN" else value


def load_progress(path: Path) -> Progress | None:
    return load_record(Progress, path)


def save_progress(progress: Progress, path: Path) -> None:
    save_record(progress, path)
