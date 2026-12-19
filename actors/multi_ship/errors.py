"""The errors a members change raises on an erroneous request (defined with the members protocol)."""
from runtime.state.members import (
    AllocationError,
    NotAPool,
    NotEnoughShips,
    PrerequisitesNotMet,
    ShipAlreadyHeld,
    ShipLeased,
    ShipNotHeld,
    UnknownShip,
)

__all__ = ["AllocationError", "NotAPool", "NotEnoughShips", "PrerequisitesNotMet", "ShipAlreadyHeld", "ShipLeased",
           "ShipNotHeld", "UnknownShip"]
