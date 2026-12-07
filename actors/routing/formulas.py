"""The game's fuel and time formulas."""
import math

FLIGHT_MULTIPLIER = {"CRUISE": 25.0, "DRIFT": 250.0, "BURN": 12.5, "STEALTH": 30.0}


def round_half_up(x: float) -> int:
    return math.floor(x + 0.5)


def distance(a: tuple[int, int], b: tuple[int, int]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def fuel_cost(dist: float, mode: str = "CRUISE", fuel_capacity: int | None = None) -> int:
    """Fuel a hop of `dist` units spends. A ship with `fuel_capacity` 0 spends none."""
    if fuel_capacity == 0:
        return 0
    if mode == "DRIFT":
        return 1
    if mode == "BURN":
        return max(2, 2 * round_half_up(dist))
    return max(1, round_half_up(dist))


def travel_seconds(dist: float, speed: int, mode: str = "CRUISE") -> int:
    """Seconds from departure to arrival for a hop of `dist` units at engine `speed`."""
    return round_half_up(round_half_up(max(1.0, dist)) * FLIGHT_MULTIPLIER[mode] / speed + 15)


PLANNED_MODES = ("CRUISE", "DRIFT")  # flight modes the planner uses; BURN is not planned (see docs/architecture.md)


FUEL_UNIT = 100  # ship fuel per unit of FUEL (market and cargo unit), per the refuel endpoint's description
