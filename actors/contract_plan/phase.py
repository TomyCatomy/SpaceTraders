"""PlanContract's phases."""
from enum import StrEnum


class PlanPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    SAW_CONTRACT = "SAW_CONTRACT"
    SAW_CONTRACTS = "SAW_CONTRACTS"
    NEGOTIATE_DOCK = "NEGOTIATE_DOCK"
    NEGOTIATE = "NEGOTIATE"
    WAYPOINTS = "WAYPOINTS"
    SAW_WAYPOINTS = "SAW_WAYPOINTS"
    MARKETS = "MARKETS"
    SAW_MARKETS = "SAW_MARKETS"
    BORROW = "BORROW"  # waiting (at most BORROW_WAIT) for the ships it asked to borrow
    DIVERT = "DIVERT"  # waiting (at most DIVERT_WAIT) for the extraction operations it asked to carry goods
    ACCEPT = "ACCEPT"
    HAULED = "HAULED"


MUTATING = frozenset({PlanPhase.NEGOTIATE_DOCK, PlanPhase.NEGOTIATE, PlanPhase.ACCEPT})
