"""One row of the run's gate data log (`Progress.data`): what a gate maker showed at a time, and the world's state."""
from datetime import datetime

from pydantic import BaseModel


class DataRow(BaseModel):
    at: datetime
    good: str  # the gate material (or bought input) the market makes
    market: str
    supply: str | None = None
    activity: str | None = None
    price: int | None = None  # its purchase price, as last read (only a ship at the market sees it)
    remaining: int | None = None  # units of the gate material still missing (None: an input)
    frozen: bool | None = None  # the market simulation looked frozen then: every row of the freeze window is tainted
