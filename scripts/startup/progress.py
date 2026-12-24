"""The controller's durable record (`Progress`): phase, milestones, decisions and credits over time, in one JSON file.

It is both the report and the controller's memory across restarts: written atomically (temp file + rename) after
every change, read back at start. Everything else the controller decides from is read from the game (the cache, the
actor store), so a lost report only loses history, never correctness.
"""
import os
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from scripts.startup.datarow import DataRow
from scripts.startup.experiment_record import FeedTest
from scripts.startup.plan import GatePlan


class Phase(StrEnum):
    """The fixed sequence. A phase is left only forward; `Progress.milestones` records when each was reached."""
    BOOT = "BOOT"  # the home system's waypoints and shipyards in the cache; contracts start
    PROBES = "PROBES"  # a probe parked at each shipyard we buy from, the rest scout
    PLAN = "PLAN"  # the gate's makers and inputs read into a GatePlan (plan_wait at most)
    TRADE = "TRADE"  # cargo ships bought into one trade pool (trade_ships); the command ship picks contracts or trading
    FLEET = "FLEET"  # the extraction fleet bought; the surveyor surveys candidate sites
    EXTRACTION = "EXTRACTION"  # one extraction operation started (mining site + gas giant site, transports)
    GATE = "GATE"  # the gate's buyers bought and BuildGate run until the gate is complete
    EARN = "EARN"  # keep earning until the spare cash target
    DONE = "DONE"

    def at_least(self, other: "Phase") -> bool:
        order = list(Phase)
        return order.index(self) >= order.index(other)


class Decision(BaseModel):
    at: datetime
    phase: Phase
    key: str  # what it is about, e.g. "buy:SHIP_PROBE", "policy", "gate"
    text: str  # the decision and why
    ok: bool | None = None  # the command's outcome (None: no command)
    error: str | None = None


class Progress(BaseModel):
    agent: str
    faction: str | None = None
    token_file: str | None = None  # where the token is (never the token itself)
    db: str | None = None
    target_credits: int
    config: dict[str, Any] = {}
    phase: Phase = Phase.BOOT
    started_at: datetime | None = None
    finished_at: datetime | None = None
    runs: int = 0  # process starts (1 + restarts)
    milestones: dict[str, datetime] = {}  # phase or event -> first reached
    decisions: list[Decision] = []
    credits: list[tuple[datetime, int]] = []  # samples
    fleet: dict[str, list[str]] = {}  # ship class -> ships, as last seen
    command_mode: str = "contract"  # what the command ship does: "contract" or "trade" (choice.py)
    command_mode_at: datetime | None = None  # since when
    contract_rate: float | None = None  # net credits/h of the latest measured contracts (kept while trading)
    contract_rate_at: datetime | None = None  # when that was measured
    feeders: list[str] = []  # ships kept for feeding the gate's makers (phases/feed.py)
    borrowed_feeders: list[str] = []  # ... of them, those on loan from the trade pool
    lasting_loans: list[str] = []  # the borrowed ones that are not for a scarce input
    attempts: dict[str, datetime] = {}  # action key -> last time it was started (for retry pacing)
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
    next_stage: dict[str, list[str]] = {}  # the gate's connected systems -> their shipyards (cfg.next_hooks)
    gate_base_prices: dict[str, int] = {}  # gate good -> its first read price (gate_caps.py)
    feed_test: FeedTest | None = None  # the one feeding pause (experiment.py)
    waits: dict[str, str] = {}  # key -> the last reason logged for waiting (logged again only when it changes)

    def reach(self, name: str, at: datetime) -> bool:
        """Record a milestone the first time; True if it is new."""
        if name in self.milestones:
            return False
        self.milestones[name] = at
        return True

    def since(self, key: str, now: datetime) -> float | None:
        """Seconds since the action `key` was last started (None: never)."""
        last = self.attempts.get(key)
        return None if last is None else (now - last).total_seconds()


def load_progress(path: Path) -> Progress | None:
    return Progress.model_validate_json(path.read_text()) if path.is_file() else None


def save_progress(progress: Progress, path: Path) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(progress.model_dump_json(indent=2))
    os.replace(tmp, path)
