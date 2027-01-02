"""The ship order command: buy ships and hand each straight to its user (the Dispatcher only)."""
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from runtime.state.handover import Then


class BuyShipsOrder(BaseModel):
    """
    Buy `count` ships of `ship_type` (a BuyShips actor) and hand each one, the moment it is bought, to what `then`
    says: a job (`{"job": kind, "params": {...}}`), a hold (`{"hold": true}`) or a running pool or extraction
    (`{"actor": id, "role": ...}`). One entry for every ship, or a list of `count` entries in purchase order; None:
    the ships go to the dispatcher like any new ship. `then` is checked before anything is bought.
    """
    type: Literal["buy_ships"] = "buy_ships"
    ship_type: str
    count: int = Field(default=1, ge=1)
    shipyard: str | None = None  # buy there; None: the cheapest known shipyard (of `system` if given, else anywhere)
    system: str | None = None  # only this system's shipyards; None: the shipyard's, else every known system
    delivery: bool = False  # rank yards by price plus fuel, jumps and ship time to where the ships are first needed
    deliver_to: str | None = None  # that place (a waypoint); None: from `then`
    time_value: float | None = Field(default=None, ge=0)  # credits per second of ship time; None: the default (20)
    ship: str | None = None  # the presence ship; None: a ship of ours docked at the yard, else an unleased one
    max_price: int | None = Field(default=None, ge=0)  # pay at most this for one ship
    then: Then | list[Then] | None = None
    max_jumps: int | None = Field(default=None, ge=0)  # how far a yard may be; None: BuyShips' default (3)

    @model_validator(mode="after")
    def _then_per_ship(self) -> Self:
        if isinstance(self.then, list) and len(self.then) != self.count:
            raise ValueError(f"`then` lists {len(self.then)} entries for {self.count} ship(s)")
        return self


BUY_COMMANDS = (BuyShipsOrder,)
