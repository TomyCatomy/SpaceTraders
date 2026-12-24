"""The expand script's record: the exploration it manages, the systems found and the money it last measured."""
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from scripts.common.progress import Record


class ExpandPhase(StrEnum):
    WAIT_GATE = "WAIT_GATE"  # the home gate is not complete yet
    START = "START"  # no exploration runs
    EXPLORE = "EXPLORE"  # it runs; the claim limit follows the money
    DONE = "DONE"  # every system reachable through built gates is claimed and read


class Found(BaseModel):
    """A claimed system and what was read of it."""
    depth: int
    reached: bool = False
    read: bool = False  # its first full market read is complete
    markets: int = 0
    shipyards: list[str] = []  # the ship types sold there
    asteroids: int = 0
    gas_giants: int = 0


class ExpandProgress(Record):
    phase: str = ExpandPhase.WAIT_GATE
    operation_id: str | None = None  # the exploration this script started or adopted
    probes: list[str] = []  # the exploration's probes, as last seen (seeds of a restart)
    systems: dict[str, Found] = {}
    routes: list[str] = []  # the best trade routes between systems, as last priced
    money: dict[str, float] = {}  # the latest measured values (money.py)
    idle_since: datetime | None = None  # since when the exploration has nothing left to do
    surveyed_at: datetime | None = None
