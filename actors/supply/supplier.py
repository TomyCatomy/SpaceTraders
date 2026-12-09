"""The supplier interface: a good, a cap, a drop-off and the reported pipeline."""
from typing import Any, Callable

from pydantic import SerializeAsAny, field_validator

from actors.cyclical import Prepare
from actors.supply.acquire import DropOffState
from runtime.parts import load_state
from runtime.state import BaseState


class SupplierState(BaseState):
    """
    Base of every supplier (subclasses declare `kind` and `phase`, and implement `ships`, `capacity` and `cut`).
    The consumer sets `units` (the batch's cap), `dropoff` and the starting `pipeline` on each batch.
    """
    good: str
    units: int = 0  # acquire at most this many units in this batch
    dropoff: SerializeAsAny[DropOffState] | None = None  # the end of the line; `ship` is filled in when it is called
    holds: dict[str, int] = {}  # cargo capacity of its ships, if known (set by the consumer)
    prepare: Prepare = Prepare.RESET  # for its cyclical actors: INIT on a supplier's first batch (set by the consumer)
    burn: bool = False  # the trips of the parts it builds itself (acquisition, stand-by) may fly BURN hops
    time_value: float | None = None  # and are valued at this many credits/s (TravelState.time_value)

    pipeline: int = 0  # reported: units acquired or still to acquire, not yet dropped off (errs high)
    acquired: int = 0
    dropped: int = 0
    left: int = 0  # units of the good its ships still held when it finished

    @field_validator("dropoff", mode="before")
    @classmethod
    def _load_dropoff(cls, value: Any) -> Any:
        return load_state(value)

    def ships(self) -> list[str]:
        """The ships a batch commands (no two running batches may share one)."""
        raise NotImplementedError

    def capacity(self, holds: dict[str, int]) -> int:
        """How many units one batch can carry at most, given each ship's cargo capacity."""
        raise NotImplementedError

    def cut(self, units: int) -> None:
        """Lower the cap to `units` (never below what is acquired already): acquire no more than that."""
        raise NotImplementedError

    def price_limit(self) -> tuple[str, int] | None:
        """(market, unit price) when a batch buys the good there and stops above that price; None otherwise (no
        limit, or not bought). The consumer sends no more of them than can buy under it (actors/supply/impact.py)."""
        return None

    def soft_limit(self) -> bool:
        """True when `price_limit` only paces: the batch buys whatever the price, and the consumer never lets the good
        wait while no batch of it is on its way to that market (actors/contract/impact.py)."""
        return False


def cut_supply(units: int) -> Callable[[BaseState], None]:
    """A `Supervisor.update` change: lower a running supplier's cap to `units`. No-op on other or finished states."""
    def change(state: BaseState) -> None:
        if isinstance(state, SupplierState) and not state.finished and units < state.units:
            state.cut(max(0, units))
    return change
