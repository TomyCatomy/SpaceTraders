"""An operation that exists before its first ship does: started with only `{buy}` entries (design 2.4)."""
from typing import Any

from pydantic import BaseModel

from runtime.control import BuyDetail


def stored_detail(detail: dict[str, Any]) -> BuyDetail:
    """A buy entry as an older run stored it: its `credit_reserve`, gone since, is dropped."""
    return BuyDetail.model_validate({k: v for k, v in detail.items() if k != "credit_reserve"})


class PendingStart(BaseModel):
    """What the dispatcher keeps of an operation with no actor yet (`DispatcherState.starts`, id = the operation id):
    its kind and params, and the ship orders buying its first ships. The first ship handed over builds the actor
    (`actors/dispatcher/starts.py`); it is dropped then, or when the orders have all ended without one."""
    kind: str
    title: str | None = None  # the operator's; else made from the first ship
    params: dict[str, Any] = {}
    orders: list[str] = []
    buys: list[dict[str, Any]] = []  # its buy entries ({role, detail}), to place the orders again after a crash
    system: str | None = None  # where its first ship will work (resolves an unset `gate` for the limits)


class QueuedOrder(BaseModel):
    """One ship order of an operation still to be placed (`DispatcherState.order_queues`, in order): its buy entries
    ({role, detail}, bought alike) and, once the dispatcher set about placing it, the id its BuyShips actor gets, so
    a crash between deciding and placing neither doubles nor skips it."""
    buys: list[dict[str, Any]]
    order_id: str | None = None
