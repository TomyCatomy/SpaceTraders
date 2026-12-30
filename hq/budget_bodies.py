"""Request bodies of the budget routes."""
from pydantic import BaseModel, ConfigDict, Field, model_validator

from runtime.budget import Route


class CargoAboard(BaseModel):
    """Which goods aboard count towards the budget: HQ values them (from its ledger and cached ships) and stores the
    result as `held`."""
    model_config = ConfigDict(extra="forbid")

    ships: list[str] = []
    destinations: dict[str, str] = {}  # ship -> the market it sells at (for `profit_cargo_kinds`)
    per_unit: float | None = Field(default=None, gt=0)  # a ship counts at most its hold at this price


class DropBody(BaseModel):
    """One-time cash for a budget, on top of its target."""
    model_config = ConfigDict(extra="forbid")

    amount: int = Field(gt=0)
    id: str = Field(min_length=1)  # sending the latest drop's id again adds nothing


class BudgetBody(BaseModel):
    """A budget beside the default one (runtime/budget/specs.py)."""
    model_config = ConfigDict(extra="forbid")

    target: int = Field(ge=0)
    routes: list[Route] = []  # none: money nothing can spend
    priority: int = 1
    funding: int = 1
    cargo_kinds: list[str] = []
    profit_cargo_kinds: list[str] = []
    held: int = Field(default=0, ge=0)  # the value of goods already bought; or let `cargo` compute it
    cargo: CargoAboard | None = None
    refill_seconds: float = Field(default=0, ge=0)  # the target is topped up this often; 0: at once

    @model_validator(mode="after")
    def _one_way_to_hold(self) -> "BudgetBody":
        if self.cargo is not None and self.held:
            raise ValueError("give `held` or `cargo`, not both")
        return self
