"""The operation commands: ships into, out of and between operations by role, stopping, and editing one
(design: docs/design/operations.md, step 5). They work on any operation through its members protocol."""
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from runtime.control.extraction import Sale


class SlotEntry(BaseModel):
    """A ship of ours in a role, at a `site` where the role has one (`mode`: a new extraction site's)."""
    model_config = ConfigDict(extra="forbid")
    ship: str
    site: str | None = None
    mode: Literal["MINE", "SIPHON"] | None = None


class BuyDetail(BaseModel):
    """Buy `count` ships of `type` into the operation (the operation exists before they arrive); the rest is
    `BuyShipsOrder`'s: `shipyard` / `system` pick the yard, `max_price` and `credit_reserve` guard the spending."""
    model_config = ConfigDict(extra="forbid")
    type: str
    count: int = Field(default=1, ge=1)
    site: str | None = None
    mode: Literal["MINE", "SIPHON"] | None = None
    shipyard: str | None = None
    system: str | None = None
    max_price: int | None = Field(default=None, ge=0)
    credit_reserve: int = Field(default=0, ge=0)
    delivery: bool = False
    deliver_to: str | None = None
    time_value: float | None = Field(default=None, ge=0)


class BuyEntry(BaseModel):
    """`{"buy": {"type": ...}}`, or flat as in the design: `{"buy": "SHIP_TYPE", "count": 2, ...}`."""
    model_config = ConfigDict(extra="forbid")
    buy: BuyDetail

    @model_validator(mode="before")
    @classmethod
    def _flat(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("buy"), str):
            return {"buy": {"type": data["buy"], **{k: v for k, v in data.items() if k != "buy"}}}
        return data


class StartOperation(BaseModel):
    """Start an operation of `kind` (`GET /operations/kinds`): `ships` by role, each an existing ship (`"SYMBOL"`,
    `{ship, site}`) or a `{buy}` entry; `params` as the kind's schema says. Nothing is bought, started or
    cancelled before everything is checked. `replace` lets it take a ship that is the only member of another
    operation (that operation is stopped)."""
    type: Literal["start_operation"] = "start_operation"
    kind: str
    ships: dict[str, list[str | SlotEntry | BuyEntry]] = {}
    params: dict[str, Any] = {}
    title: str | None = Field(default=None, min_length=1, max_length=200)
    labels: list[str] = []
    replace: bool = False

    def ship_symbols(self) -> list[str]:
        return [e if isinstance(e, str) else e.ship for entries in self.ships.values() for e in entries
                if isinstance(e, (str, SlotEntry))]


class AddMembers(BaseModel):
    """Add free ships to a running operation as `role` (default: its only live role), at `site` where the role has
    one. A hold on them is lifted. `buy` entries are ships to buy into the operation (an order per entry, each ship
    handed over when bought, as a `{buy}` entry of `StartOperation`). `mode`, `sale` and `drift` describe a new
    extraction site; `inits` are a cyclical pool's per-ship init actors."""
    type: Literal["add_members"] = "add_members"
    operation_id: str
    ships: list[str] = []
    buy: list[BuyDetail] = []
    role: str | None = None
    site: str | None = None
    mode: Literal["MINE", "SIPHON"] | None = None
    sale: Sale | None = None
    drift: bool | None = None
    inits: dict[str, dict[str, Any]] = {}

    @model_validator(mode="after")
    def _something(self) -> Self:
        if not self.ships and not self.buy:
            raise ValueError("give `ships` or `buy` entries")
        return self


class _Selection(BaseModel):
    """Which members: the given ships, or `count` of them as the operation picks (restricted to `role`)."""
    role: str | None = None
    ships: list[str] | None = None
    count: int | None = Field(default=None, ge=0)
    finish_task: bool = False  # a cyclical copy in the middle of its task ends it first

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if (self.ships is None) == (self.count is None):
            raise ValueError("give exactly one of `ships` and `count`")
        return self


class RemoveMembers(_Selection):
    """Take ships out of a running operation. They are held (automation leaves them alone) unless `release`. Ships
    lent to the operation count too (a `count` takes its own ships first, then lent ones); they always go back to
    their lender, `release` does not apply to them, and the operation's `borrow` falls by their number."""
    type: Literal["remove_members"] = "remove_members"
    operation_id: str
    release: bool = False


class MoveMembers(_Selection):
    """Move members to another operation (`to`, as `to_role` at `site`), or, with no `to`, to another site of this
    one (`site`). With `finish_task` the move to another operation completes in the background."""
    type: Literal["move_members"] = "move_members"
    operation_id: str
    to: str | None = None
    to_role: str | None = None
    site: str | None = None
    mode: Literal["MINE", "SIPHON"] | None = None
    sale: Sale | None = None
    drift: bool | None = None
    inits: dict[str, dict[str, Any]] = {}


class StopOperation(BaseModel):
    """Stop an operation (cancel it and its spawned actors). Its ships are held, or idle with `release`; a loaned
    ship goes back to its home. Idempotent on a finished operation."""
    type: Literal["stop_operation"] = "stop_operation"
    operation_id: str
    release: bool = False


class UpdateOperation(BaseModel):
    """Change what may change while it runs: `title`, `labels`, `params` (only the kind's live ones, `x-live`); `target`
    (automation, a later step) is refused."""
    type: Literal["update_operation"] = "update_operation"
    operation_id: str
    title: str | None = Field(default=None, min_length=1, max_length=200)
    labels: list[str] | None = None
    params: dict[str, Any] | None = None
    target: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _something(self) -> Self:
        if all(v is None for v in (self.title, self.labels, self.params, self.target)):
            raise ValueError("nothing to change: give `title`, `labels`, `params` or `target`")
        return self


OPERATION_COMMANDS = (StartOperation, AddMembers, RemoveMembers, MoveMembers, StopOperation, UpdateOperation)
