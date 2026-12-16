"""The plan's side of asking extraction operations to carry goods: the request, and what it remembers of the answer."""
from datetime import datetime, timedelta

from pydantic import BaseModel

from runtime.state import DiversionItem, DiversionRequest

DIVERT_WAIT = timedelta(seconds=60)  # how long the plan waits for the dispatcher to put its request to the operations


class DiversionState(BaseModel):
    asked_until: datetime | None = None  # set when the plan asks (phase DIVERT); it waits for the answer until then
    claim_until: datetime | None = None  # the claims lapse then (the end of the sourcing window)
    answered: bool = False  # the dispatcher put the request to every operation
    granted: list[str] = []  # the operations that took their share (their units count as the contract's pipeline)
    done: bool = False  # asked, answered (or given up on); the haul may start


class ContractDiversions:
    """Mixed into ContractPlanState: the diversion hooks (runtime/state/diversions.py)."""

    def diversion_request(self) -> DiversionRequest | None:
        d = self.diversion
        if self.finished or self.phase.value != "DIVERT" or d.asked_until is None or d.answered or d.done:
            return None
        items = [DiversionItem(op_id=c.op_id, good=good, units=c.units, until=d.claim_until, seconds=c.seconds,
                             cross=c.cross, via=c.via, back=c.back)
                 for good, c in self.sourcing.choices()]
        return DiversionRequest(holder=self.actor_id, contract_id=self.contract_id, items=items,
                                market=self.drop_market()) if items else None

    def diversions_granted(self, op_ids: list[str]) -> None:
        if self.diversion.asked_until is not None and not self.diversion.done:
            self.diversion.granted = sorted(set(op_ids))
            self.diversion.answered = True
