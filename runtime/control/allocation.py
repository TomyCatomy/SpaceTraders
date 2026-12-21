"""The hold commands: keep idle ships from automation, give them back."""
from typing import Literal

from pydantic import BaseModel, Field


class HoldShips(BaseModel):
    """Keep ships from automation (it starts nothing on them) until `release_ships`."""
    type: Literal["hold_ships"] = "hold_ships"
    ships: list[str] = Field(min_length=1)


class ReleaseShips(BaseModel):
    """Give held ships back to automation, which may use them at once."""
    type: Literal["release_ships"] = "release_ships"
    ships: list[str] = Field(min_length=1)


ALLOCATION_COMMANDS = (HoldShips, ReleaseShips)
