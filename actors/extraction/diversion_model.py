"""The diversion claim and the state mixin that holds it (see diversion.py)."""
from datetime import datetime

from pydantic import BaseModel

from runtime.state import DiversionItem, DiversionRequest


class Diversion(BaseModel):
    holder: str  # the contract plan's actor id
    contract_id: str
    good: str
    units: int
    until: datetime
    delivered: int = 0
    cross: bool = False  # the contract is in another system: its deliveries jump there (via) and back (back)
    via: list[str] = []
    back: list[str] = []
    market: str | None = None  # a supply plan's market: the units are sold there (SellAtMarket), not delivered
    reserved: dict[str, int] = {}  # ship -> units its running leg may deliver for this diversion

    def outstanding(self, now: datetime) -> int:
        return 0 if now >= self.until else max(0, self.units - self.delivered)

    def open_units(self, now: datetime) -> int:
        """Units no running leg is reserved for."""
        return max(0, self.outstanding(now) - sum(self.reserved.values()))


class ExtractionDiversions:
    """Mixed into ExtractionState: the diversion hooks (runtime/state/diversions.py)."""

    def claim_diversion(self, request: DiversionRequest, item: DiversionItem) -> bool:
        if self.finished or item.op_id != self.actor_id:
            return False
        if not any(d.holder == request.holder and d.good == item.good for d in self.diversions):
            self.diversions = [*self.diversions, Diversion(holder=request.holder, contract_id=request.contract_id,
                                                           good=item.good, units=item.units, until=item.until,
                                                           cross=item.cross, via=item.via, back=item.back,
                                                           market=request.market)]
        return True

    def diverted_outstanding(self, contract_id: str, now: datetime) -> dict[str, int]:
        out: dict[str, int] = {}
        for d in [] if self.finished else self.diversions:
            if d.contract_id == contract_id:
                out[d.good] = out.get(d.good, 0) + d.outstanding(now)
        return out

    def diverted_delivered(self, contract_id: str) -> int:
        return sum(d.delivered for d in self.diversions if d.contract_id == contract_id)

    def release_diversion(self, holder: str) -> None:
        self.diversions = [d for d in self.diversions if d.holder != holder]
