"""The allocation commands: start pools, move ships in and out of them, hold ships, assign jobs by hand."""
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, model_validator


class StartPool(BaseModel):
    """Start a multi-ship actor (pool) running `template` once on each of `ships` and on each ship added later."""
    type: Literal["start_pool"] = "start_pool"
    template: dict[str, Any]  # an actor state as JSON (its `kind`), with a `ship` field the pool fills in
    ships: list[str] = Field(min_length=1)
    prerequisites: dict[str, Any] = {}  # ShipPrerequisites as JSON
    cyclical: bool = False  # a cyclical pool: `template` must be a cyclical actor
    inits: dict[str, dict[str, Any]] = {}  # cyclical pools: ship -> its own init actor state


class AddShips(BaseModel):
    """Add ships to a running pool (it leases them at once and starts a copy on each)."""
    type: Literal["add_ships"] = "add_ships"
    actor_id: str  # the pool
    ships: list[str] = Field(min_length=1)
    inits: dict[str, dict[str, Any]] = {}  # cyclical pools: ship -> its own init actor state


class ShipsOrCount(BaseModel):
    """Which ships of a pool: the given ones, or a count the pool picks (`removal_order`: idle ones first)."""
    ships: list[str] | None = None  # these ships
    count: int | None = Field(default=None, ge=0)  # or this many, as the pool picks them (idle ones first)
    allow_finish_task: bool = False  # cyclical pools: a copy in the middle of its task finishes it first

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if (self.ships is None) == (self.count is None):
            raise ValueError("give exactly one of `ships` and `count`")
        return self


class RemoveShips(ShipsOrCount):
    """Take ships out of a running pool. They are held (the dispatcher leaves them alone) unless `hold` is false."""
    type: Literal["remove_ships"] = "remove_ships"
    actor_id: str  # the pool
    hold: bool = True


class MoveShips(ShipsOrCount):
    """Take ships out of one running pool and add them to another. With `allow_finish_task` the move completes in the
    background once their tasks end (events `dispatcher.ships_moved` / `dispatcher.allocation_failed`)."""
    type: Literal["move_ships"] = "move_ships"
    from_actor_id: str
    to_actor_id: str
    inits: dict[str, dict[str, Any]] = {}  # cyclical target pool: ship -> its own init actor state


class HoldShips(BaseModel):
    """Keep ships from the dispatcher (it assigns them no job) until `release_ships` or the next policy."""
    type: Literal["hold_ships"] = "hold_ships"
    ships: list[str] = Field(min_length=1)


class ReleaseShips(BaseModel):
    """Give held ships back to the dispatcher, which may assign them a job at once."""
    type: Literal["release_ships"] = "release_ships"
    ships: list[str] = Field(min_length=1)


class AssignJob(BaseModel):
    """Start a registered job kind on a ship now, as the dispatcher would (an assignment), whatever the policy says.
    The ship must be free (no actor holds it); a hold on it is lifted. With `replace`, the one single-ship actor
    holding it (a station, stay, scout probe, contract or trade job of its own) is cancelled first, in the same
    command, the ship held from the dispatcher in between; a ship in a pool, an extraction, an order or an actor of
    several ships is refused (the error names the command to use instead)."""
    type: Literal["assign_job"] = "assign_job"
    ship: str
    job: str
    params: dict[str, Any] = {}
    replace: bool = False


ALLOCATION_COMMANDS = (StartPool, AddShips, RemoveShips, MoveShips, HoldShips, ReleaseShips, AssignJob)
