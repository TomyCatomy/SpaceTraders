"""A trip whose refuel the agent could not pay goes on with what is in the tank: slower where it must."""
from actors.routing import Hop, distance, fuel_cost


def mode_within_fuel(hop: Hop, origin: tuple[int, int], there: tuple[int, int], fuel: int, capacity: int) -> str:
    """The planned mode if the tank covers the hop, else CRUISE if that does, else DRIFT (1 fuel)."""
    for mode in (hop.mode, "CRUISE"):
        if fuel_cost(distance(origin, there), mode, capacity) <= fuel:
            return mode
    return "DRIFT"
