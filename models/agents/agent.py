from typing import Optional

from pydantic import BaseModel


class Agent(BaseModel):
    # Only included on your own agent (absent for public agents).
    accountId: Optional[str] = None
    symbol: str
    headquarters: str
    credits: int
    startingFaction: str
    shipCount: int
