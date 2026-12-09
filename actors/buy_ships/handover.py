"""Bought ships and handing them over (`then`): BuyShips claims each from its purchase until the dispatcher takes it."""
from pydantic import BaseModel

from runtime.leases import ship_lease
from runtime.state import Handed, HandHold, ShipHandover, Then


class Bought(BaseModel):
    symbol: str
    ship_type: str
    shipyard: str
    price: int | None = None
    estimated: bool = False  # the purchase response was lost: `price` is the last quote
    then: Then | None = None  # what the ship is for (None: the dispatcher's, like any new ship)
    info: dict | None = None  # the ship as bought (ShipInfo JSON), for the receiver
    released: bool = False  # no longer claimed: the dispatcher holds it while handing it over
    handed: Handed | None = None  # where it went, once settled


def then_for(then: Then | list[Then] | None, index: int) -> Then | None:
    """What the `index`-th ship bought (0 = first) is for: the list's entry (past its end: held), or the one entry."""
    if not isinstance(then, list):
        return then
    return then[index] if index < len(then) else HandHold(hold=True)


class _Handing:
    """BuyShipsState's handover hooks (runtime/state/hooks.py). Needs `bought`, `then`, `before`, `fleet`, `status`."""

    def handover_claims(self) -> set[str]:
        """Bought ships waiting to be handed over: claimed from the purchase step on."""
        return {ship_lease(b.symbol) for b in self.bought if b.then is not None and not b.released}

    def ship_handovers(self) -> list[ShipHandover]:
        return [ShipHandover(ship=b.symbol, then=b.then, info=b.info or {}) for b in self.bought
                if b.then is not None and not b.released]

    def hand_over(self, ship: str, handed: Handed | None) -> None:
        for b in self.bought:
            if b.symbol == ship and b.then is not None:
                b.released = True
                b.handed = handed or b.handed

    def handing(self) -> list[str]:
        """Ships bought for someone whose handover is not settled yet: the order waits for them before it ends."""
        return [b.symbol for b in self.bought if b.then is not None and b.handed is None]

    def known_fleet(self) -> set[str] | None:
        if self.then is None or self.before is None or self.finished:
            return None
        return set(self.before) | set(self.fleet)

