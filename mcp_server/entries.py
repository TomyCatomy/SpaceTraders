"""Typed ship entries of `start_operation` / `add_ships`: a ship symbol, `{ship, site, mode}` or `{buy: {...}}`."""
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Discriminator, Field, Tag

Mode = Literal["MINE", "SIPHON"]


class Buy(BaseModel):
    """Ships to buy into the operation; `site` and `mode` (extraction) go in here, not beside `buy`."""
    model_config = ConfigDict(extra="forbid")
    type: str = Field(description="ship type, e.g. SHIP_MINING_DRONE")
    count: int = Field(default=1, ge=1)
    site: str | None = Field(default=None, description="extraction: the waypoint the ships work at")
    mode: Mode | None = Field(default=None, description="extraction: MINE or SIPHON (a new site's)")
    shipyard: str | None = None
    system: str | None = None
    max_price: int | None = Field(default=None, ge=0)
    credit_reserve: int = Field(default=0, ge=0)
    delivery: bool = False
    deliver_to: str | None = None
    time_value: float | None = Field(default=None, ge=0)


class BuyEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    buy: Buy


class SlotEntry(BaseModel):
    """A ship of ours in a role, with the extraction `site` it works at (`mode`: for a new site)."""
    model_config = ConfigDict(extra="forbid")
    ship: str
    site: str | None = None
    mode: Mode | None = None


def _kind(value: Any) -> str:
    if isinstance(value, str):
        return "ship"
    return "buy" if isinstance(value, dict) and "buy" in value else "slot"


Entry = Annotated[Annotated[str, Tag("ship")] | Annotated[SlotEntry, Tag("slot")] | Annotated[BuyEntry, Tag("buy")],
                  Discriminator(_kind)]


def plain(value: Any) -> Any:
    """A request body from entries: models dumped without their unset fields."""
    if isinstance(value, BaseModel):
        return value.model_dump(exclude_none=True)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value
