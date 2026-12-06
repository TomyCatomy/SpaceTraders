from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel


class ContractPayment(BaseModel):
    onAccepted: int
    onFulfilled: int


class ContractOrder(BaseModel):
    """One delivery term. Called ContractDeliverGood in the API spec."""
    tradeSymbol: str
    destinationSymbol: str
    unitsRequired: int
    unitsFulfilled: int


# Name used by the API spec.
ContractDeliverGood = ContractOrder


class ContractTerms(BaseModel):
    deadline: datetime
    payment: ContractPayment
    deliver: Optional[List[ContractOrder]] = None


class Contract(BaseModel):
    id: str
    factionSymbol: str
    type: str  # PROCUREMENT, TRANSPORT or SHUTTLE
    terms: ContractTerms
    accepted: bool
    fulfilled: bool
    expiration: datetime  # deprecated by the API; same as deadlineToAccept
    deadlineToAccept: Optional[datetime] = None
