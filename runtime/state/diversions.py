"""Diversions: a top-level node asks another operation to carry units of a good to it (the contract plan asks the
extraction operations to deliver part of their yield to its contract), answered by whoever mediates (the dispatcher)."""
from datetime import datetime

from pydantic import BaseModel


class DiversionItem(BaseModel):
    """`units` of `good` that operation `op_id` is asked to carry until `until`; `seconds` is what it expects."""
    op_id: str
    good: str
    units: int
    until: datetime
    seconds: int = 0
    cross: bool = False  # the operation is in another system: deliveries jump there (via) and back (back)
    via: list[str] = []
    back: list[str] = []


class DiversionRequest(BaseModel):
    """What the holder (a contract plan, claiming `contract_id`, or a supply plan with a `market`) asks for now."""
    holder: str
    contract_id: str  # the diversion's key (a supply plan: its own, no contract)
    items: list[DiversionItem]
    market: str | None = None  # a market to sell the units at (a supply plan), instead of a contract to deliver to


class DiversionHooks:
    """Mixed into BaseState: every hook is a no-op by default."""

    def diversion_request(self) -> DiversionRequest | None:
        """What this top-level node asks other operations to carry to it now (answered by `claim_diversion`)."""
        return None

    def diversions_granted(self, op_ids: list[str]) -> None:
        """A `Supervisor.update` change on the asking node: these operations took their share."""

    def claim_diversion(self, request: DiversionRequest, item: DiversionItem) -> bool:
        """A `Supervisor.update` change on the asked operation: take `item` for the holder (idempotent). Whether it
        did."""
        return False

    def diverted_outstanding(self, contract_id: str, now: datetime) -> dict[str, int]:
        """Units per good this operation still has to carry for the contract (claimed, not yet delivered, not
        lapsed): what the contract may count on."""
        return {}

    def diverted_delivered(self, contract_id: str) -> int:
        """Units this operation has delivered so far for the key (a supply plan counts them as sold)."""
        return 0

    def release_diversion(self, holder: str) -> None:
        """A `Supervisor.update` change: stop carrying anything for `holder` (idempotent)."""
