"""Targets: how many ships an operation should have, per role, and how the dispatcher fills a shortfall."""
from datetime import datetime
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from runtime.state.members import Member


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TargetBuy(_Strict):
    """Buy what idle ships do not cover, as the budget allows; `max_price` caps one ship's price."""
    ship_type: str
    max_price: int | None = Field(default=None, ge=0)
    shipyard: str | None = None  # buy there; None: the cheapest known yard (of `system` if given)
    system: str | None = None


class TargetSpec(_Strict):
    """What `PATCH /operations/{id}` takes as `target`: `ships` (all roles) and / or per-role counts; `buy` is optional.
    An empty object removes the target."""
    ships: int | None = Field(default=None, ge=0)
    roles: dict[str, int] = {}
    buy: TargetBuy | None = None

    @property
    def empty(self) -> bool:
        return self.ships is None and not self.roles and self.buy is None

    @model_validator(mode="after")
    def _sane(self) -> Self:
        if self.buy is not None and self.ships is None and not self.roles:
            raise ValueError("`buy` needs `ships` or `roles`")
        if any(n < 0 for n in self.roles.values()):
            raise ValueError("role counts cannot be negative")
        return self


class Target(TargetSpec):
    """A stored target with what the dispatcher noted while filling it: the open purchase and why the last failed."""
    order: str | None = None  # the open purchase (a BuyShips actor), at most one
    last_error: str | None = None  # the last purchase's failure: the operation is stuck below its target
    retry_at: datetime | None = None  # no new purchase before (after a failed one)

    @field_validator("buy", mode="before")
    @classmethod
    def _stored_buy(cls, buy: Any) -> Any:
        """A target an older run stored may hold `credit_reserve`, gone since: dropped."""
        return {k: v for k, v in buy.items() if k != "credit_reserve"} if isinstance(buy, dict) else buy

    @classmethod
    def of(cls, spec: TargetSpec) -> Self:
        return cls(**spec.model_dump())


def counts(members: list[Member], incoming: dict[str, int]) -> dict[str, int]:
    """Role -> ships it has or is about to have; ships on loan out do not count."""
    have = dict(incoming)
    for member in members:
        if not member.lent:
            have[member.role] = have.get(member.role, 0) + 1
    return have


def shortfalls(target: TargetSpec, members: list[Member], incoming: dict[str, int], default_role: str
               ) -> dict[str, int]:
    """Role -> ships missing against the role counts and the total (whose shortfall goes to `default_role`, after
    the roles' own)."""
    have = counts(members, incoming)
    missing = {role: n - have.get(role, 0) for role, n in target.roles.items() if n > have.get(role, 0)}
    if target.ships is not None:
        total = target.ships - sum(have.values()) - sum(missing.values())
        if total > 0:
            missing[default_role] = missing.get(default_role, 0) + total
    return missing


def view(target: Target, members: list[Member], incoming: dict[str, int], default_role: str) -> dict[str, Any]:
    """The target as an operation's view shows it."""
    missing = shortfalls(target, members, incoming, default_role)
    have = sum(counts(members, incoming).values())
    wanted = target.ships if target.ships is not None else sum(target.roles.values())
    note = None
    if missing:
        how = f", cannot buy: {target.last_error}" if target.last_error else \
            (", buying" if target.order else ", no idle ship fits")
        note = f"below target: {have} of {wanted}{how}"
    return {**target.model_dump(mode="json"), "members": have, "shortfall": missing, "message": note}
