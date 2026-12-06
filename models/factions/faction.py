from typing import List, Optional

from pydantic import BaseModel


class FactionTrait(BaseModel):
    symbol: str
    name: str
    description: str


class Faction(BaseModel):
    symbol: str
    name: str
    description: str
    headquarters: Optional[str] = None
    traits: List[FactionTrait]
    isRecruiting: bool
