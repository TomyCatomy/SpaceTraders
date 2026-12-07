"""The errors MultiShipControl raises on an erroneous request."""


class AllocationError(ValueError):
    """An erroneous add or remove; nothing was changed."""


class NotAPool(AllocationError):
    """The actor is unknown, not a multi-ship actor, or not running."""


class UnknownShip(AllocationError):
    """No such ship in the fleet."""


class PrerequisitesNotMet(AllocationError):
    """The ship does not meet the pool's prerequisites."""


class ShipLeased(AllocationError):
    """Another actor holds the ship."""


class ShipAlreadyHeld(AllocationError):
    """The ship is already in this pool."""


class ShipNotHeld(AllocationError):
    """The ship is not in this pool."""


class NotEnoughShips(AllocationError):
    """Asked to remove more ships than the pool holds."""
