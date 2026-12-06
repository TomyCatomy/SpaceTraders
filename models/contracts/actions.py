"""Request and response bodies of contract actions (accept, deliver, fulfill, negotiate)."""
from pydantic import BaseModel

from models.agents.agent import Agent
from models.contracts.contract import Contract
from models.fleet.ship import ShipCargo


class ContractAgentResponse(BaseModel):
    """Body of accept and fulfill responses: the updated contract and agent (credits include the payment)."""
    contract: Contract
    agent: Agent


AcceptContractResponse = ContractAgentResponse
FulfillContractResponse = ContractAgentResponse


class DeliverContractReq(BaseModel):
    shipSymbol: str
    tradeSymbol: str
    units: int  # >= 1


class DeliverContractResponse(BaseModel):
    contract: Contract
    cargo: ShipCargo


class NegotiateContractResponse(BaseModel):
    contract: Contract
