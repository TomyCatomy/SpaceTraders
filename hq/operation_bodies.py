"""Request bodies and the member view of the operation routes (`/operations/{id}/ships`, `/sites`, PATCH)."""
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from fastapi import Depends
from pydantic import BaseModel, ConfigDict, Field, model_validator

from hq.deps import Services
from hq.errors import HQError
from runtime.control import BuyDetail
from runtime.control.extraction import Sale


async def known_operation(hq: Services, operation_id: str) -> dict[str, Any]:
    """The operation the path names, or 404 `unknown_operation` (the dispatcher's records, finished ones too)."""
    found = hq.dispatcher.operation(operation_id)
    if found is None:
        raise HQError(404, f"unknown operation {operation_id}", "unknown_operation")
    return found


Known = Annotated[dict[str, Any], Depends(known_operation)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt field is a 422, not silently ignored


class StopParams(BaseModel):
    release: bool = False  # leave the ships idle (automation may take them at once) instead of held


class PatchBody(_Body):
    title: str | None = None
    labels: list[str] | None = None
    params: dict[str, Any] | None = None  # settings marked `x-live` in the kind's schema (else 422 bad_params)
    target: dict[str, Any] | None = None  # automation's target (`{}` removes it)

    @model_validator(mode="after")
    def _something(self) -> Self:
        if all(v is None for v in (self.title, self.labels, self.params, self.target)):
            raise ValueError("nothing to change: give `title`, `labels`, `params` or `target`")
        return self


class AddBody(_Body):
    ships: list[str] = []
    buy: list[BuyDetail] = []  # ships to buy into the operation: an order each, every ship handed over when bought
    role: str | None = None  # default: the operation's only live role
    site: str | None = None  # roles tied to a site (extraction); a new site is made with `mode`
    mode: Literal["MINE", "SIPHON"] | None = None
    sale: Sale | None = None
    drift: bool | None = None
    inits: dict[str, dict[str, Any]] = {}  # cyclical pools: ship -> its own init actor state

    @model_validator(mode="after")
    def _something(self) -> Self:
        if not self.ships and not self.buy:
            raise ValueError("give `ships` or `buy` entries")
        return self


class RemoveBody(_Body):
    role: str | None = None
    ships: list[str] | None = None
    count: int | None = Field(default=None, ge=0)
    finish_task: bool = False
    release: bool = False

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if (self.ships is None) == (self.count is None):
            raise ValueError("give exactly one of `ships` and `count`")
        return self


class MoveBody(RemoveBody):
    to: str | None = None  # another operation; none: another site of this one
    to_role: str | None = None
    site: str | None = None
    mode: Literal["MINE", "SIPHON"] | None = None
    sale: Sale | None = None
    drift: bool | None = None
    inits: dict[str, dict[str, Any]] = {}


class SiteBody(_Body):
    sale: Sale | None = None  # who sells the site's yield, from each extractor's next cycle
    keep: list[str] | None = None  # goods held back, not sold (a list replaces the old one; [] clears)
    jettison: list[str] | None = None  # goods dumped right after extraction (a list replaces the old one)
    goods: dict[str, str | None] | None = None  # good -> own mode (transport, here, best, auto, keep, jettison)
    backup: dict[str, str | None] | None = None  # kept good -> what happens with no room (transport|here|best|jettison)
    prefer_goods: list[str] | None = None  # the goods the site's surveyor keeps its surveys for


class MemberShip(BaseModel):
    """A member with what the fleet view knows of the ship."""
    ship: str
    role: str
    site: str | None
    lent: bool
    lent_from: str | None = None  # a borrowed ship: the operation that lent it (remove it here to give it back)
    lent_to: str | None = None  # a pool's lent ship: the borrower (remove it there; here it is refused)
    state: str | None  # idle | working | incoming | held (None: not in the last scan)
    eligible_at: datetime | None
    location: dict[str, Any] | None
