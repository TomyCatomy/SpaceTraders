"""What the supervisor remembers: its phase, the reset it runs to, and the processes it started."""
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from scripts.common.progress import Record


class Phase(StrEnum):
    REGISTER = "REGISTER"
    STARTUP = "STARTUP"  # HQ up, scripts.startup until the home gate is complete
    HANDOVER = "HANDOVER"
    EXPAND = "EXPAND"  # scripts.expand until the reset
    DONE = "DONE"  # the server has reset


class Started(BaseModel):
    pid: int
    argv: list[str]


class SuperviseRecord(Record):
    phase: Phase = Phase.REGISTER
    reset_at: datetime | None = None
    processes: dict[str, Started] = {}  # name -> the one running, so a restarted supervisor ends it first
    restarts: dict[str, int] = {}
