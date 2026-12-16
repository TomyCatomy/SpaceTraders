"""An operation that exists before its first ship does: started with only `{buy}` entries (design 2.4)."""
from typing import Any

from pydantic import BaseModel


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
