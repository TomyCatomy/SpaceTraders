"""Scrapping a ship (GET and POST /my/ships/{shipSymbol}/scrap), as in the OpenAPI spec (ScrapTransaction)."""
from datetime import datetime

from pydantic import BaseModel

from models.agents.agent import Agent


class ScrapTransaction(BaseModel):
    waypointSymbol: str
    shipSymbol: str
    totalPrice: int
    timestamp: datetime


class ScrapQuoteResponse(BaseModel):
    """Body of the GET: what scrapping the ship would pay."""
    transaction: ScrapTransaction


class ScrapShipResponse(BaseModel):
    """Body of the POST: the ship is gone and `totalPrice` was paid to the agent."""
    agent: Agent
    transaction: ScrapTransaction
