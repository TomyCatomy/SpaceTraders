"""A ship read from the written-back cache, for steps before an action."""
from datetime import timedelta

from actors.fetch.states import FetchShipState

SHIP_MAX_AGE = timedelta(hours=6)  # since the last full read: bounds what a lost write-back leaves behind


def known_ship(ship: str, fresh: bool = False) -> FetchShipState:
    """The ship as the written-back cache has it; `fresh` (after a failure, or a doubt): ask the server."""
    if fresh:
        return FetchShipState(ship=ship)
    return FetchShipState(ship=ship, max_age=SHIP_MAX_AGE, written_back=True)
