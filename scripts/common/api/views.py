"""What HQ answers about the running dispatcher and the game, as the script's own types."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from scripts.common.api.actors import RunningActor


class ShipInfo(BaseModel):
    """A ship as the dispatcher last scanned it."""
    symbol: str
    role: str
    frame: str
    system: str
    waypoint: str
    nav_status: str
    arrival: datetime | None = None
    fuel: int = 0
    fuel_capacity: int = 0
    cargo_units: int = 0
    cargo_capacity: int = 0
    mounts: list[str] = []

    @property
    def can_survey(self) -> bool:
        return any(m.startswith("MOUNT_SURVEYOR") for m in self.mounts)


class BudgetState(BaseModel):
    """What `GET /budget/budgets` says of a budget's own money."""
    name: str
    balance: int | None = None  # what is left of this period's allowance
    drop: int = 0  # one-time cash not yet spent
    dropped_at: datetime | None = None
    target: int = 0
    held: int = 0  # goods aboard counted towards the target

    @property
    def cash_target(self) -> int:
        """The credits it wants to hold."""
        allowance = self.target if self.balance is None else self.balance
        return max(0, allowance + self.drop - self.held)


class DispatcherView(BaseModel):
    """`GET /observation`."""
    scanned_at: datetime | None
    ships: list[ShipInfo]
    policy: dict[str, Any]
    refused: dict[str, list[str]]
    leased: list[str]
    held: list[str] = []
    incoming: int
    actors: list[RunningActor]
    operations: list[dict[str, Any]]
    history: list[dict[str, Any]]


class AgentData(BaseModel):
    symbol: str
    credits: int
    headquarters: str
    shipCount: int  # every ship owned: a purchase's or scrap's answer carries it


class AgentRead(BaseModel):
    agent: AgentData
    fetched_at: datetime
