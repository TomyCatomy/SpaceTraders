"""The script's side of HQ's HTTP API: its own types for what it sends, and the client that sends them. Nothing here
imports the runtime; the types serialize to what HQ's routes read."""
from scripts.common.api.actors import Batch, RunningActor, Site, Template, given
from scripts.common.api.automation import (
    AddRule,
    DeleteRule,
    Do,
    Join,
    Match,
    OrderRules,
    Policy,
    Rule,
    SetAutomation,
    Start,
    UpdateRule,
)
from scripts.common.api.client import HqClient
from scripts.common.api.commands import (
    AddMembers,
    BuyDetail,
    BuyEntry,
    BuyShips,
    MoveMembers,
    RemoveMembers,
    ScrapShip,
    SetExtractionSale,
    SetTradingSettings,
    SlotEntry,
    StartActor,
    StartOperation,
    StopOperation,
    UpdateOperation,
)
from scripts.common.api.computed import FlightTime, ScoutPlan, SiteRank
from scripts.common.api.game import (
    Construction,
    Contract,
    Market,
    Outcome,
    Price,
    SupplyChain,
    Survey,
    TradeRound,
    Waypoint,
)
from scripts.common.api.history import LedgerEntry, LedgerGroup, MarketReads, PricePoint
from scripts.common.api.reads import HqUnavailable
from scripts.common.api.results import ErrorKind, Result
from scripts.common.api.views import AgentRead, BudgetState, DispatcherView, ShipInfo

__all__ = [
    "AddMembers", "AddRule", "AgentRead", "Batch", "BudgetState", "BuyDetail", "BuyEntry", "BuyShips", "Construction",
    "Contract", "DeleteRule",
    "DispatcherView", "Do", "ErrorKind", "HqClient", "HqUnavailable", "Join", "LedgerEntry",
    "LedgerGroup", "Market", "MarketReads", "PricePoint", "Match", "MoveMembers",
    "OrderRules", "Outcome", "Policy", "Price", "RemoveMembers", "Result", "Rule", "SetAutomation", "SetExtractionSale",
    "SetTradingSettings",
    "FlightTime", "RunningActor", "ScoutPlan", "ScrapShip", "ShipInfo", "Site", "SiteRank", "SlotEntry", "Start",
    "StartActor",
    "StartOperation",
    "StopOperation", "SupplyChain", "Survey", "Template", "TradeRound", "UpdateOperation", "UpdateRule", "Waypoint",
    "given",
]
