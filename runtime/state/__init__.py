"""
Persistent actor state.

Everything an actor needs to resume after a restart lives on its state object, never in a coroutine's locals.
States form a tree: a node that has called a sub-actor holds the child's state in `sub`, so the whole tree is saved
and loaded as one document.
"""
from runtime.state.base import BaseState, Status, state_from_dict, state_from_json
from runtime.state.diversions import DiversionItem, DiversionRequest
from runtime.state.handover import HandActor, Handed, HandHold, HandJob, ShipHandover, Then
from runtime.state.loans import ShipRequest
from runtime.state.members import Member, Removal, RoleSpec
from runtime.state.tree import (
    ChildFailed,
    cancel_tree,
    finished_children,
    finished_sub,
    newly_finished_children,
    running_children,
)

__all__ = [
    "BaseState", "ChildFailed", "DiversionItem", "DiversionRequest", "HandActor", "HandHold", "HandJob", "Handed",
    "Member", "Removal", "RoleSpec", "ShipHandover", "ShipRequest", "Status", "Then", "cancel_tree",
    "finished_children", "finished_sub", "newly_finished_children", "running_children", "state_from_dict",
    "state_from_json",
]
