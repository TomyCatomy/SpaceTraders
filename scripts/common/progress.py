"""A script's durable record: phase, milestones, decisions and credits over time, in one JSON file.

It is both the report and the controller's memory across restarts: written atomically (temp file + rename) after
every change, read back at start.
"""
import os
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel


class Decision(BaseModel):
    at: datetime
    phase: str
    key: str  # what it is about, e.g. "buy:SHIP_PROBE", "gate"
    text: str  # the decision and why
    ok: bool | None = None  # the command's outcome (None: no command)
    error: str | None = None


class Record(BaseModel):
    """The part of a script's record every script has."""
    agent: str
    db: str | None = None
    token_file: str | None = None  # where the token is (never the token itself)
    config: dict[str, Any] = {}
    phase: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    runs: int = 0  # process starts (1 + restarts)
    milestones: dict[str, datetime] = {}  # phase or event -> first reached
    decisions: list[Decision] = []
    credits: list[tuple[datetime, int]] = []  # samples
    attempts: dict[str, datetime] = {}  # action key -> last time it was started (for retry pacing)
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


R = TypeVar("R", bound=Record)


def load_record(shape: type[R], path: Path) -> R | None:
    return shape.model_validate_json(path.read_text()) if path.is_file() else None


def save_record(record: Record, path: Path) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(record.model_dump_json(indent=2))
    os.replace(tmp, path)


def elapsed(start: datetime | None, at: datetime) -> str:
    if start is None:
        return "?"
    minutes = int((at - start).total_seconds() // 60)
    return f"{minutes // 60}h{minutes % 60:02d}"
