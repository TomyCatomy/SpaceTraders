"""The script's side of HQ's HTTP API: its own types for what it sends, and the client that sends them. Nothing here
imports the runtime; the types serialize to what HQ's routes read."""
from scripts.startup.api.automation import (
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
from scripts.startup.api.client import HqClient
from scripts.startup.api.commands import (
    AddMembers,
    BuyDetail,
    BuyEntry,
    MoveMembers,
    RemoveMembers,
    SetExtractionSale,
    SlotEntry,
    StartActor,
    StartOperation,
    StopOperation,
    UpdateOperation,
)
from scripts.startup.api.results import ErrorKind, Result

__all__ = [
    "AddMembers", "AddRule", "BuyDetail", "BuyEntry", "DeleteRule", "Do", "ErrorKind", "HqClient", "Join", "Match",
    "MoveMembers", "OrderRules", "Policy", "RemoveMembers", "Result", "Rule", "SetAutomation", "SetExtractionSale",
    "SlotEntry", "Start", "StartActor", "StartOperation", "StopOperation", "UpdateOperation", "UpdateRule",
]
