from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel


class MarketItem(BaseModel):
    """A good a market lists, without prices. Called TradeGood in the API spec."""
    symbol: str
    name: str
    description: str


class Transaction(BaseModel):
    """Called MarketTransaction in the API spec."""
    waypointSymbol: str
    shipSymbol: str
    tradeSymbol: str
    type: str
    units: int
    pricePerUnit: int
    totalPrice: int
    timestamp: datetime


class TradeGood(BaseModel):
    """A good's prices at a market. Called MarketTradeGood in the API spec."""
    symbol: str
    type: str  # EXPORT, IMPORT or EXCHANGE
    tradeVolume: int
    supply: str
    activity: Optional[str] = None
    purchasePrice: int
    sellPrice: int


class Market(BaseModel):
    symbol: str
    exports: List[MarketItem]
    imports: List[MarketItem]
    exchange: List[MarketItem]
    # Only present while one of the agent's ships is at the waypoint.
    transactions: Optional[List[Transaction]] = None
    tradeGoods: Optional[List[TradeGood]] = None
